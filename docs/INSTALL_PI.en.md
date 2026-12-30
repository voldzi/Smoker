# Install Udírna on a Raspberry Pi

[Česky](INSTALL_PI.cs.md) · [Overview](../README.en.md)

**Pi 0.9.0**

First download and verify both files below. For a new Pi continue to step 1. For a Pi on 0.4.0, extract the archive and go straight to [Upgrade](#upgrade).

This guide sets up a standalone device on a local network. Use 64-bit Raspberry Pi OS Lite with Python 3.11–3.14. A 32-bit installation needs packages compatible with its OS and Python version. Internet access is useful to download dependencies and set the clock during initial setup. Afterward the Pi measures and stores its history locally.

## Download and verify

From the [Smoker 0.9.0 release](https://github.com/voldzi/Smoker/releases/tag/v0.9.0), download the [source archive](https://github.com/voldzi/Smoker/releases/download/v0.9.0/udirna-pi-0.9.0.tar.gz) and [SHA-256 checksum](https://github.com/voldzi/Smoker/releases/download/v0.9.0/udirna-pi-0.9.0.tar.gz.sha256). Save both files to your home directory on the Pi. If you have already verified and extracted the archive, use that directory.

```sh
cd "$HOME" &&
sha256sum -c udirna-pi-0.9.0.tar.gz.sha256 &&
mkdir Smoker-0.9.0 &&
tar -xzf udirna-pi-0.9.0.tar.gz -C Smoker-0.9.0 --strip-components=1 &&
cd Smoker-0.9.0 && pwd
```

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

Connect the Pi to your existing Wi-Fi or Ethernet and reserve its private IPv4 address in your router. Connect your iPhone, iPad or Apple TV to the same network. Bonjour discovery requires local multicast to reach both devices.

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

Enter the source directory. The IP, subnet and probe IDs below are examples.

```sh
cd "$HOME/Smoker-0.9.0" && pwd
```

Create a dedicated environment and a service account.

```sh
getent passwd udirna >/dev/null || sudo useradd --system --user-group --no-create-home --shell /usr/sbin/nologin udirna
sudo install -d -m 0755 /opt/udirna
sudo python3 -m venv /opt/udirna/venv
sudo /opt/udirna/venv/bin/python -m pip install -r requirements.lock
sudo /opt/udirna/venv/bin/python -m pip install --no-deps .
```

Check that the command prints `0.9.0` before creating the configuration.

```sh
sudo /opt/udirna/venv/bin/python -I -c 'from udirna import VERSION; print(VERSION)'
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

- **iPhone, iPad and Apple TV.** Select the Pi found over Bonjour or enter its IP and port 8444. Use the app password. The app verifies the Pi's identity when pairing and saves it for later. On iPhone or iPad, allow Udírna to access the local network if asked.
- **Safari and other browsers.** Open `https://<Pi-IP>:8445/` and use the service password. The browser needs to trust the public root certificate for this installation. Obtain only `/etc/udirna/web-ca.crt` over a trusted local connection such as previously verified SSH. Compare its fingerprint with `sudo openssl x509 -in /etc/udirna/web-ca.crt -noout -fingerprint -sha256` before installing it. On iPhone or iPad, enable full trust in **Settings → General → About → Certificate Trust Settings** after installing the certificate. [Apple's instructions](https://support.apple.com/en-us/102390)
- **First batch.** Check both live readings, confirm probe roles, and review your operating limits in Service. Select the Smoker profile, start a test batch, log a fuel addition, finish, and open History. The setup temperatures are example equipment limits for you to review.

The web certificate is valid for 397 days after creation. If the app certificate or Pi address changes, pair the app again if needed. Keep a private backup of the configuration and the database so you can restore the same identity and history. See [customization and maintenance](USE_PI.en.md).

[Raspberry Pi OS and Python documentation](https://www.raspberrypi.com/documentation/computers/os.html)

## 5. Verify standalone operation

Finish the test batch and check **History** for the fuel event. When no session is active, run `sudo systemctl reboot`. After reconnecting, check `systemctl is-active udirna.service avahi-daemon.service`, both fresh readings and the previous history. You can also disconnect the router’s internet uplink while keeping the local network running.

If the web interface is unavailable after a restart, compare `ip -br -4 address` with the installation address. If you see a certificate warning, check the IP, clock and certificate fingerprint before entering the service password.

## Upgrade

These steps cover **0.4.0 → 0.9.0** for a Pi installed with this guide and the `udirna.service` unit. Check the version and service first. Adapt the paths and steps if your setup differs.

```sh
sudo /opt/udirna/venv/bin/python -I -c 'from udirna import VERSION; print(VERSION)'
systemctl is-active udirna.service
```

Finish any active session. Pick a completed batch with one fuel addition in History for the check below. Allow space for a copy of the environment, configuration and database. Use the fresh directory from [Download and verify](#download-and-verify). Skip `setup_lan init` when upgrading.

```sh
cd "$HOME/Smoker-0.9.0" && pwd
```

Run the entire block from `Smoker-0.9.0`. It builds the wheel and creates a private backup first. **Record the printed backup path** for rollback. The backup command checks the integrity of the SQLite copy. The service stops only for package replacement. Both releases use the same dependencies.

```sh
(
  set -eu
  python3 -m venv .build
  .build/bin/python -m pip wheel --no-deps --wheel-dir dist .
  wheel="$PWD/dist/udirna_core-0.9.0-py3-none-any.whl"
  test -f "$wheel"
  python=/opt/udirna/venv/bin/python
  sudo "$python" -I -c 'from udirna import VERSION; assert VERSION == "0.4.0", VERSION'
  backup=$(sudo mktemp -d /var/backups/udirna-0.4.0.XXXXXXXX)
  echo "$backup"
  sudo cp -a /etc/udirna "$backup/config"
  sudo cp -a /opt/udirna/venv "$backup/venv"
  sudo "$python" -I -m udirna.run backup /var/lib/udirna/udirna.sqlite "$backup/history.sqlite"
  sudo systemctl stop udirna.service
  sudo "$python" -I -m pip install --no-index --no-deps "$wheel"
  sudo "$python" -I -m pip check
  sudo "$python" -I -c 'from udirna import VERSION; assert VERSION == "0.9.0", VERSION'
  sudo systemctl start udirna.service
  systemctl is-active udirna.service
)
```

Verify `active`, version 0.9.0, live readings, existing probe IDs and access from the paired app. In **History**, select **Around refuelling**, then **Whole batch**. Check the start, wood addition and finish. Expand **Expert** and compare the refuel time with the journal entry. Some details may be missing from older sessions. [Analysis guide](USE_PI.en.md#analysis)

The optional [Wi-Fi helper](#wi-fi) is installed separately.

### Roll back to the previous version

If package installation or startup fails, check `sudo journalctl -u udirna.service -n 40`. Only run the next block if the backup completed. Replace the example path on the `backup=` line with the exact path printed during the upgrade. This restores the application environment and keeps the current data and certificates in place.

```sh
(
  set -eu
  backup=/var/backups/udirna-0.4.0.XXXXXXXX
  sudo test -x "$backup/venv/bin/python"
  sudo test ! -e /opt/udirna/venv-failed-0.9.0
  sudo systemctl stop udirna.service
  sudo mv -T /opt/udirna/venv /opt/udirna/venv-failed-0.9.0
  sudo cp -a "$backup/venv" /opt/udirna/venv
  sudo systemctl start udirna.service
  systemctl is-active udirna.service
)
```

Recheck version `0.4.0`, both fresh readings and History. The backup contains private keys and credentials. Keep it outside the public repository and protect the off-card copy too. [Data management](USE_PI.en.md)

## Wi-Fi

**I have a prepared device.** In the iPhone or iPad app, open Settings and choose **Scan private code** or enter the app address and password. After pairing, open **Smoker Wi-Fi**. The app code grants the same access as the app password. Keep it out of photo libraries, GitHub and email. The web password is separate.

**I am preparing the card.** Start with Raspberry Pi Imager. Configure Wi-Fi there or use Ethernet for the first connection and follow steps 1–4. Reserve the Pi's Wi-Fi address on the router. This source archive does not include an OS image.

### Optional Wi-Fi management

From the extracted directory, run the commands below. The helper manages WPA2 Personal on `wlan0` using NetworkManager or a private `/etc/wpa_supplicant/wpa_supplicant-wlan0.conf` file. It listens on a local socket. Installing this service leaves the current network unchanged.

```sh
sudo apt install iw wpasupplicant qrencode
sudo install -D -o root -g root -m 0755 deploy/lan/wifi_agent.py /usr/local/lib/udirna/wifi_agent.py
sudo install -o root -g root -m 0644 deploy/lan/udirna-wifi@.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now udirna-wifi@udirna.service
systemctl is-active udirna-wifi@udirna.service
sudo /opt/udirna/venv/bin/python -m udirna.setup_lan credentials --qr
```

1. End any active measurement. From the home network, open **Smoker Wi-Fi** on iPhone or iPad, or sign in to the HTTPS web interface. Monitoring works over a configured VPN. Changing Wi-Fi requires local access.
2. Scan or enter the network name and password manually. Keep the same reserved Pi IP address, subnet and identity. Changing the IP requires separate certificate provisioning.
3. Join the new network on the phone and return to the wizard. Confirm the connection within **120 seconds**. If the password fails or confirmation never arrives, the helper attempts to restore the previous profile. Keep the Pi powered throughout.
4. Check that the sample ages update for both probes. If neither network works, use Ethernet or a local console to repair networking. Preserve the existing configuration and database, then try the original pairing on the restored address.

### First connection without home Wi-Fi · experimental

For the person preparing a fresh standalone card with NetworkManager, hotspot support and no recorded sessions. Test on a separate card first. Prepare a wired or console recovery route. Display the private app QR code as above. In a private terminal run

```sh
sudo apt install dnsmasq-base
sudo /usr/bin/python3 -I -B /usr/local/lib/udirna/wifi_agent.py --arm-setup
```

Keep the separate setup Wi-Fi code, confirm with `YES` and shut the Pi down normally. Disconnect Ethernet and boot. On the next boot without an active route, a protected `Udirna-…` network can appear for one phone for up to 10 minutes. Join it, stay connected without internet and scan the app code in Udírna. Enter your home network and complete steps 2–4 above. After expiry or a reboot the temporary network stays off until explicitly armed again. Keep both codes private.
