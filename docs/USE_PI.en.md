# Operation and customization

[Česky](USE_PI.cs.md) · [Installation](INSTALL_PI.en.md)

Use the language switch in the web header. The iPhone and Apple TV apps follow the selected app or system language.

## Readings, batches, and history

Switch between **Smoker** and **Sauna** after finishing the current session. Set probe roles and names in the service web interface. When assigning roles, verify each probe's live response separately. In Smoker mode you can set the lower, target, and upper temperatures, the estimate horizon, and the time allowed for readings to settle after an intervention.

1. Start a batch from the overview. The apps offer a product catalog and a custom name. Weight and a planned check time are optional.
2. During the batch, log a fuel addition or door opening. The operational estimate uses the temperature trend and configured limits. When weather is enabled the Pi also evaluates an experimental estimate based on comparable sessions. This second estimate is used to assess accuracy and does not change operational alerts.
3. Finish the batch and open history. A probe that stops reporting is marked unavailable. An interruption leaves a gap in the chart.

The web exports CSV and JSON. iPhone shares CSV. Apple TV displays the summary, chart, and events. Notifications in the standard iPhone app are available while it is open and connected to the Pi.

## Before adding wood

- Check both reading ages and Pi power. Current undervoltage, a past incident and unavailable diagnostics are different states. A USB power supply alone cannot report how many hours the power bank will last.
- To identify probes between batches, start identification. Warm just one cool probe in your hand. Wait for any hot probe to cool down first. Check the proposed roles against the readings and confirm both assignments.
- **Alert lead time** determines how early the alert should sound before the predicted lower limit. **Walk time** is the time to reach the smoker. **Pause after adding wood or opening the door** lets the chamber settle.
- During steady cooling, the Pi estimates when to check the fire, including walking time and the usual response delay. The default response allowance is five minutes. It switches to a median after at least three consistent, comparable recoveries. Log the actual time you add wood. A new intervention or missing reading may interrupt learning.
- On the web, open **Settings → Advanced → Forecast accuracy**. It shows the average error in minutes for two estimates. Reaching the lower limit and recovery after adding wood are scored separately. Once you add wood, we cannot check when the temperature would have reached the limit without it. Never delay refuelling to collect data.
- Choose **Around refuelling** for the five minutes on either side of the last wood addition. **Whole batch** restores the full timeline. Chart reduction preserves extremes and summaries use valid readings.
- On a private device enable extended viewing for one batch. The browser becomes read-only after 30 minutes. Viewing expires after at most 18 hours. Sign in again to make changes. Managed installations can expose a separately confirmed shutdown in Settings after recording ends. The standard installation does not manage system power.

### Phone and TV

On the live dashboard during a batch, Apple TV keeps the screen awake if the option is enabled. Controls dim after a minute of inactivity and brighten again on an alarm. The system handles idle time in history, in the background or after a prolonged disconnection.

### Power, time and the Sauna profile

If voltage is low, check the power supply and cable. On iPhone, choose **Settings → Pi power → Silence low voltage**. On Apple TV, choose **Settings → Device → Silence low voltage on this TV**. On the web, choose the compact warning below the temperature overview. The setting is specific to each device or browser. A small indicator, diagnostics and all other alarms remain available. Turn the same option off to restore the full warning.

Raspberry Pi OS uses `systemd-timesyncd` to synchronize its clock. After startup, allow time to reach a time server. Check synchronization and the time zone with `timedatectl status`. If the Pi is offline and offers manual synchronization, set the time from the phone. This leaves earlier unverified timestamps unchanged.

After ending a session, you can switch the profile for all connected devices. **Sauna** shows both temperatures and their difference. Recording starts without warm-up. Existing history is preserved. Sauna has no upper temperature alarm, refuel logging, refuel prediction or smoking assistant. Use independent overheat protection for your sauna.

### Optional AI on iPhone

AI is off by default. The Pi calculates the forecast and alarms locally.

1. In **Settings → Optional AI**, choose **Use OpenAI address** or enter the HTTPS address of a trusted gateway ending in `/chat/completions`. Use your own API key for that service. Signing in to ChatGPT or Codex alone is insufficient.
2. Tap **Load available models**. Your provider receives the key for authorization without readings. Choose a text model supporting Chat Completions or enter its ID manually if there is no list. Tap **Send test without readings**, then **Save and enable** after it succeeds. Remove the key from the iPhone Keychain in Settings at any time.
3. While cooling with a valid forecast or in a fully loaded, completed smoking session, tap **What matters? · AI**. Review the destination and summary, then tap **Send once**. The assistant selects one explanation from verified facts. Each subsequent summary requires another confirmation. The provider may retain the request and charge for it.

[Wi-Fi setup](INSTALL_PI.en.md#wi-fi)

## Local networks and VPN

The service listens on the IP chosen during setup. In the service web interface, **Allowed networks** lets you add the client subnet of an existing VPN. Make this change from the home network. Over VPN, use the saved Pi address or enter it manually. The web and API have their own authentication. Use a VPN for remote access and keep the ports on private networks.

Away from home, a local network is sufficient for the Pi and clients. The Wi-Fi router can operate without internet. Permit local traffic between devices. Update the Pi configuration and certificates if its address changes.

## Optional weather

A new installation starts with `"weather": "off"` in `/etc/udirna/runtime.json`. After enabling it, set the location in the service web interface. The Pi sends the chosen coordinates to Open-Meteo. The readings come from a weather model.

- For personal non-commercial use under the free API terms, set `"weather": "personal"`.
- To use your own paid access, set `"weather": "customer"` and point `"weather_key_file"` to the absolute path of a file containing your API key. Keep it readable only by the administrator and the service account. Restart `udirna.service` afterward.

The standard iPhone release reads weather from the Pi. Local readings and history remain available with weather disabled. [Open-Meteo terms](https://open-meteo.com/en/terms) · [Paid API access](https://open-meteo.com/en/pricing)

## Optional Home Assistant

For MQTT discovery, use a broker you manage. Install the dependencies on the Pi and copy the example to your private configuration. Supply your own device ID, broker address, and credentials. Use TLS and an existing private route for connections outside a trusted local network.

```sh
sudo /opt/udirna/venv/bin/python -m pip install -r deploy/ios-pi/mqtt-requirements.lock
sudo install -m 0600 deploy/ios-pi/mqtt.example.json /etc/udirna/mqtt.json
sudoedit /etc/udirna/mqtt.json
sudo /opt/udirna/venv/bin/python deploy/ios-pi/mqtt_bridge.py /etc/udirna/mqtt.json /etc/udirna/runtime.json
```

After testing, run the bridge with your usual service manager. It reads the Pi's loopback API. Sauna and Smoker have separate MQTT device identities. Only the active profile publishes current temperatures. Set `"language": "en"` for English entity labels.

## Backups, updates, and retention

The session list shows the latest 50 sessions. Older sessions remain in the database until the owner replaces or removes it. The Pi periodically prunes idle samples. Check free space during recording. A warning can appear below 128 MiB and sample recording pauses below 64 MiB. Missing readings cannot be reconstructed.

The database is `/var/lib/udirna/udirna.sqlite` by default. History stays on the Pi and is managed by its owner. Starting with an empty database starts a new history. Back up the configuration and database to private storage.

```sh
sudo /opt/udirna/venv/bin/python -m udirna.run backup \
  /var/lib/udirna/udirna.sqlite /var/backups/udirna-before-update.sqlite
```

The backup command checks the copy with SQLite. Use a unique destination for each backup because the command replaces an existing destination file. Keep a protected copy of `/etc/udirna` off the card as well. Test restoration on a separate copy in an isolated environment.

For 0.3.2 to 0.4.0, follow the [upgrade, verification and rollback steps](INSTALL_PI.en.md#upgrade).

When no session is active, stop the service, install the new release into the existing environment, and start the service again. Keep the previous release archive for rollback. To restore the database itself, first stop the service and keep a separate copy of the most recent data. Include version numbers, observed behavior, and relevant status in public reports. Keep passwords, keys, private configuration, and history backups in private storage.
