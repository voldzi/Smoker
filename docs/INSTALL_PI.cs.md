# Instalace Udírny na Raspberry Pi

[English](INSTALL_PI.en.md) · [Přehled](../README.md)

**Pi 0.9.0**

Nejprve stáhni a ověř oba soubory níže. Pro nové zařízení pokračuj krokem 1. Z verze 0.4.0 přejdi po rozbalení přímo na [aktualizaci](#aktualizace).

Tento postup je pro samostatnou instalaci v místní síti. Použij Raspberry Pi OS Lite 64 bit s Pythonem 3.11–3.14. U 32bitové instalace potřebuješ kompatibilní balíčky pro konkrétní systém a Python. Při prvním stažení balíčků a nastavování hodin potřebuješ síť s internetem. Potom Pi měří a ukládá historii místně.

## Stažení a ověření

Z [vydání Smoker 0.9.0](https://github.com/voldzi/Smoker/releases/tag/v0.9.0) stáhni [zdrojový archiv](https://github.com/voldzi/Smoker/releases/download/v0.9.0/udirna-pi-0.9.0.tar.gz) a [kontrolní součet SHA-256](https://github.com/voldzi/Smoker/releases/download/v0.9.0/udirna-pi-0.9.0.tar.gz.sha256). Ulož oba soubory do domovské složky na Pi. Pokud už máš ověřený a rozbalený archiv, použij jeho adresář.

```sh
cd "$HOME" &&
sha256sum -c udirna-pi-0.9.0.tar.gz.sha256 &&
mkdir Smoker-0.9.0 &&
tar -xzf udirna-pi-0.9.0.tar.gz -C Smoker-0.9.0 --strip-components=1 &&
cd Smoker-0.9.0 && pwd
```

## 1. Připoj sondy

Před zapojováním odpoj napájení. Obě třívodičové sondy DS18B20 mohou sdílet jednu sběrnici. Řiď se označením výrobce sondy. Stejná barva nemusí u různých výrobců znamenat stejný vývod.

| Vodič sondy | Raspberry Pi |
| --- | --- |
| VDD | 3,3 V, fyzický pin 1 |
| GND | Zem, fyzický pin 6 |
| DQ | GPIO4, fyzický pin 7 |
| Rezistor | Jeden 4,7 kΩ mezi DQ a 3,3 V pro společnou sběrnici |

V `sudo raspi-config` zapni **Interface Options → 1-Wire** a restartuj Pi. Pak vypiš skutečné identifikátory.

```sh
ls -d /sys/bus/w1/devices/28-*
```

Pokračuj, až když uvidíš dvě různá ID začínající na `28-`. Pokud chybí, zkontroluj při vypnutém napájení společnou zem, datový vodič a rezistor. Jestli role neznáš, potvrď je po instalaci v servisu podle živé odezvy při zahřátí jedné sondy v ruce. Teplotní odolnost kabelu a průchodky ověř podle údajů dodavatele a elektroniku umísti mimo horký prostor.

## 2. Připrav místní síť a závislosti

Připoj Pi běžným způsobem k Wi‑Fi nebo Ethernetu. V routeru rezervuj jeho privátní IPv4 adresu. Ke stejné síti připoj iPhone, iPad nebo Apple TV. Pro zkoušku Bonjour musí tato síť přenášet místní multicast mezi zařízeními.

```sh
ip -br -4 address
ip -4 route
python3 --version
sudo apt update
sudo apt install git python3-venv openssl avahi-daemon
timedatectl status
```

Před vytvořením certifikátu zkontroluj datum a čas. Veřejný postup používá hodiny operačního systému a potvrzení synchronizace službou systemd-timesyncd. Pokud Pi po startu ještě nemá ověřený čas, teploty a uplynulá doba se ukládají dál. Historie takový kalendářní čas označí.

## 3. Založ novou konfiguraci

Přejdi do adresáře se zdroji. Ukázková IP adresa, síť a ID sond níže jsou zástupné hodnoty.

```sh
cd "$HOME/Smoker-0.9.0" && pwd
```

Založ oddělené prostředí a účet služby.

```sh
getent passwd udirna >/dev/null || sudo useradd --system --user-group --no-create-home --shell /usr/sbin/nologin udirna
sudo install -d -m 0755 /opt/udirna
sudo python3 -m venv /opt/udirna/venv
sudo /opt/udirna/venv/bin/python -m pip install -r requirements.lock
sudo /opt/udirna/venv/bin/python -m pip install --no-deps .
```

Ověř, že příkaz vypíše `0.9.0`, než vytvoříš konfiguraci.

```sh
sudo /opt/udirna/venv/bin/python -I -c 'from udirna import VERSION; print(VERSION)'
```

V příkladu nahraď IP adresu, síť a obě ID sond. Název se zobrazí při vyhledání. Časová zóna je volitelná a používá názvy IANA. Existující adresář `/etc/udirna` inicializátor odmítne přepsat.

```sh
sudo /opt/udirna/venv/bin/python -m udirna.setup_lan init \
  --ip 192.168.50.20 --network 192.168.50.0/24 \
  --chamber 28-000000000001 --ambient 28-000000000002 \
  --name "Udírna na terase" --timezone Europe/Prague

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

Při chybě zkontroluj `sudo journalctl -u udirna.service -n 40`. Instalace používá vlastní soubory v `/etc/udirna`, `/opt/udirna` a `/var/lib/udirna`. Adresu Pi nadále přiděluje tvoje síť.

## 4. Přihlas se a ověř obě sondy

V soukromém terminálu zobraz adresu a dvě různá hesla.

```sh
sudo /opt/udirna/venv/bin/python -m udirna.setup_lan credentials
```

- **iPhone, iPad a Apple TV.** Vyber Pi nalezené přes Bonjour, případně zadej jeho IP s portem 8444. Použij heslo aplikace. Aplikace ověří identitu Pi při párování a uloží ji pro další připojení. V nastavení zařízení případně povol Udírně přístup k místní síti.
- **Safari a další prohlížeče.** Otevři `https://<IP-Pi>:8445/` a použij servisní heslo. Prohlížeč potřebuje důvěřovat veřejnému kořenovému certifikátu z této konkrétní instalace. Přenes pouze `/etc/udirna/web-ca.crt` bezpečnou místní cestou, například přes již ověřené SSH spojení. Před instalací porovnej otisk příkazem `sudo openssl x509 -in /etc/udirna/web-ca.crt -noout -fingerprint -sha256`. Na iPhonu nebo iPadu po instalaci certifikátu zapni plnou důvěru v **Nastavení → Obecné → Informace → Nastavení důvěryhodnosti certifikátu**. [Postup Apple](https://support.apple.com/en-us/102390)
- **První dávka.** V servisu ověř obě sondy podle živé odezvy, potvrď role a zkontroluj vlastní pracovní meze. V profilu Udírna založ zkušební dávku, zapiš přiložení, ukonči ji a otevři historii. Provozní meze v ukázce jsou pouze příklady nastavení přístroje.

Webový certifikát platí 397 dní od vytvoření. Po výměně certifikátu aplikace nebo IP adresy může být potřeba nové párování. Zálohuj soukromou konfiguraci a databázi, aby bylo možné obnovit stejnou identitu i historii. Viz [vlastní nastavení a údržba](USE_PI.cs.md).

[Dokumentace Raspberry Pi OS a Pythonu](https://www.raspberrypi.com/documentation/computers/os.html)

## 5. Zkontroluj samostatný provoz

Ukonči zkušební dávku. Zkontroluj, že je na stránce **Historie** uložená i událost přiložení. Potom mimo aktivní měření restartuj Pi pomocí `sudo systemctl reboot`. Po opětovném připojení ověř `systemctl is-active udirna.service avahi-daemon.service`, obě čerstvé teploty a původní historii. Odpojit můžeš i internetovou přípojku routeru. Místní síť musí zůstat v provozu.

Pokud se web po restartu neotevře, porovnej `ip -br -4 address` s adresou z instalace. Při varování o certifikátu nejprve ověř adresu, čas a otisk certifikátu. Servisní heslo zadávej jen na ověřeném webu.

## Aktualizace

Tímto postupem přejdeš z **0.4.0 na 0.9.0**, pokud jsi původní verzi instaloval podle tohoto návodu s jednotkou `udirna.service`. Zkontroluj verzi a stav služby. Jestli používáš jiné umístění nebo jinou verzi, přizpůsob kroky své instalaci.

```sh
sudo /opt/udirna/venv/bin/python -I -c 'from udirna import VERSION; print(VERSION)'
systemctl is-active udirna.service
```

Ukonči aktivní seanci. V historii si vyber dokončenou dávku s jedním přiložením pro pozdější kontrolu. Ujisti se, že máš místo na kopii prostředí, konfigurace a databáze. Použij nový adresář z části [Stažení a ověření](#stažení-a-ověření). Kroky s `setup_lan init` přeskoč.

```sh
cd "$HOME/Smoker-0.9.0" && pwd
```

Spusť celý blok v adresáři `Smoker-0.9.0`. Nejprve se sestaví instalační balíček a vytvoří se soukromá záloha. **Poznamenej si vypsanou cestu** pro případ návratu. Příkaz zálohy kontroluje integritu kopie SQLite. Služba se zastaví až před výměnou balíčku. Závislosti obou vydání jsou stejné.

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

Po spuštění ověř stav `active`, verzi 0.9.0, obě živé teploty, původní ID sond a přístup z dříve spárované aplikace. V **Historii** otevři dávku, zvol **Okolo přiložení** a potom **Celá dávka**. Ověř začátek, přiložení a konec. Potom rozbal **Expert** a porovnej čas přiložení se záznamem v deníku. U starších dávek mohou podrobnosti chybět. [Průvodce rozborem](USE_PI.cs.md#rozbor)

Průvodce Wi-Fi se instaluje zvlášť, viz [Wi-Fi](#wi-fi).

### Návrat k předchozí verzi

Pokud výměna balíčku selže nebo se služba nespustí, zkontroluj `sudo journalctl -u udirna.service -n 40`. Následující blok použij jen po vytvoření úplné zálohy. V řádku `backup=` nahraď ukázkovou cestu tou, kterou vypsala aktualizace. Obnoví se pouze prostředí aplikace. Aktuální data a certifikáty zůstanou na místě.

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

Znovu ověř verzi `0.4.0`, obě čerstvá měření a historii. Záloha obsahuje soukromé klíče a přístupové údaje. Uchovej ji mimo veřejný repozitář a chraň i její kopii mimo kartu. [Správa dat](USE_PI.cs.md)

## Wi-Fi

**Už mám připravenou krabičku.** Na iPhonu nebo iPadu otevři Nastavení Udírny. U nespárované aplikace zvol **Načíst soukromý kód** nebo zadej adresu a heslo aplikace. Po spárování vyber **Wi-Fi Udírny**. Heslo k webu je jiné. Kód pro párování má stejnou hodnotu jako heslo aplikace. Nedávej ho do fotogalerie, na GitHub ani do e-mailu.

**Teprve připravuji kartu.** Začni Raspberry Pi Imagerem. Pro první přístup nastav Wi-Fi v Imageru nebo použij ethernetový kabel a dokonči kroky 1–4. Rezervuj IP pro Wi-Fi adaptér Pi. Vlastní instalační obraz se s tímto archivem nedodává.

### Volitelná správa domácí Wi-Fi

V rozbaleném adresáři spusť následující příkazy. Průvodce obsluhuje jednu síť WPA2 Personal na `wlan0`. Podporuje NetworkManager a samostatnou konfiguraci `/etc/wpa_supplicant/wpa_supplicant-wlan0.conf` s omezenými oprávněními. Služba běží samostatně, přijímá povely místní zásuvkou a po instalaci ponechá nastavení sítě beze změny.

```sh
sudo apt install iw wpasupplicant qrencode
sudo install -D -o root -g root -m 0755 deploy/lan/wifi_agent.py /usr/local/lib/udirna/wifi_agent.py
sudo install -o root -g root -m 0644 deploy/lan/udirna-wifi@.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now udirna-wifi@udirna.service
systemctl is-active udirna-wifi@udirna.service
sudo /opt/udirna/venv/bin/python -m udirna.setup_lan credentials --qr
```

1. Na iPhonu, iPadu nebo na přihlášeném webu přes HTTPS otevři **Wi-Fi Udírny**. Připoj se z domácí sítě a ukonči případné měření. Přes VPN lze měřit, změna Wi-Fi z VPN je zablokovaná.
2. Vyhledej síť nebo napiš její přesný název a heslo. Tato verze předpokládá stejnou rezervovanou IP, podsíť a identitu Pi. Na jinou adresu nejdřív připrav certifikáty a nový postup připojení.
3. Přepni telefon do vybrané sítě. Vrať se do průvodce a do **120 sekund** potvrď spojení. Při špatném hesle nebo chybějícím potvrzení se pomocná služba pokusí obnovit původní profil. Během zkoušky nevypínej napájení.
4. Zkontroluj, že se mění stáří vzorků obou sond. Když není dostupná ani původní síť, použij kabel a místní správu systému. Nezakládej novou konfiguraci a nemaž databázi. Po obnovení původní adresy zkus dřívější párování.

### První připojení bez domácí Wi-Fi · zkušební režim

Pouze pro správce samostatné nové karty s NetworkManagerem, podporou přístupového bodu a prázdnou historií. Tento postup zatím vyžaduje zkoušku na oddělené kartě. Předem zajisti přístup přes kabel nebo místní konzoli. Připrav QR pro aplikaci podle postupu výše. V soukromém terminálu spusť

```sh
sudo apt install dnsmasq-base
sudo /usr/bin/python3 -I -B /usr/local/lib/udirna/wifi_agent.py --arm-setup
```

Uschovej druhý kód pro jednorázovou Wi-Fi, potvrď `YES` a řádně vypni Pi. Odpoj kabel sítě a zapni Pi. Na dalším startu bez síťové trasy se může až na 10 minut objevit zabezpečená síť `Udirna-…` pro jeden telefon. Zvol ji na telefonu, zůstaň připojený i bez internetu a uvnitř Udírny použij kód pro aplikaci. Do průvodce zadej domácí síť a potvrď připojení podle kroků 2–4. Po vypršení času nebo restartu se instalační síť sama znovu nezapne. Oba kódy chraň před cizími lidmi.
