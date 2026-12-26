# Instalace Udírny na Raspberry Pi

[English](INSTALL_PI.en.md) · [Přehled](../README.md)

**Vydání 0.3.2** · [Stáhnout zdroje a kontrolní součet](https://github.com/voldzi/Smoker/releases/tag/v0.3.2)

Pro novou instalaci začni krokem 1. Pokud už měříš s verzí 0.3.1, přejdi přímo na [aktualizaci](#aktualizace).

Tento postup je pro samostatnou instalaci v místní síti. Použij Raspberry Pi OS Lite 64 bit s Pythonem 3.11–3.14. U 32bitové instalace potřebuješ kompatibilní balíčky pro konkrétní systém a Python. Při prvním stažení balíčků a nastavování hodin potřebuješ síť s internetem. Potom Pi měří a ukládá historii místně.

**Stažení bez Gitu.** Z vydání stáhni do stejného adresáře soubory `udirna-pi-0.3.2.tar.gz` a `udirna-pi-0.3.2.tar.gz.sha256`. V kroku 3 nebo při aktualizaci můžeš místo klonování použít následující příkazy. Pokračuj jen po úspěšné kontrole a rozbalení do prázdného adresáře.

```sh
sha256sum -c udirna-pi-0.3.2.tar.gz.sha256 &&
mkdir Smoker-0.3.2 &&
tar -xzf udirna-pi-0.3.2.tar.gz -C Smoker-0.3.2 --strip-components=1 &&
cd Smoker-0.3.2 && pwd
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

Připoj Pi běžným způsobem k Wi‑Fi nebo Ethernetu. V routeru rezervuj jeho privátní IPv4 adresu. Ke stejné síti připoj iPhone nebo Apple TV. Pro zkoušku Bonjour musí tato síť přenášet místní multicast mezi zařízeními.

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

Stáhni konkrétní vydání do nového adresáře. Ukázková IP adresa, síť a ID sond níže jsou zástupné hodnoty.

```sh
git clone --depth 1 --branch v0.3.2 https://github.com/voldzi/Smoker.git Smoker-0.3.2 &&
cd Smoker-0.3.2 && pwd
```

Založ oddělené prostředí a účet služby.

```sh
getent passwd udirna >/dev/null || sudo useradd --system --user-group --no-create-home --shell /usr/sbin/nologin udirna
sudo install -d -m 0755 /opt/udirna
sudo python3 -m venv /opt/udirna/venv
sudo /opt/udirna/venv/bin/python -m pip install -r requirements.lock
sudo /opt/udirna/venv/bin/python -m pip install --no-deps .
```

Ověř, že příkaz vypíše `0.3.2`, než vytvoříš konfiguraci.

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

- **iPhone a Apple TV.** Vyber Pi nalezené přes Bonjour, případně zadej jeho IP s portem 8444. Použij heslo aplikace. Aplikace ověří identitu Pi při párování a uloží ji pro další připojení. V nastavení telefonu případně povol Udírně přístup k místní síti.
- **Safari a další prohlížeče.** Otevři `https://<IP-Pi>:8445/` a použij servisní heslo. Prohlížeč potřebuje důvěřovat veřejnému kořenovému certifikátu z této konkrétní instalace. Přenes pouze `/etc/udirna/web-ca.crt` bezpečnou místní cestou, například přes již ověřené SSH spojení. Před instalací porovnej otisk příkazem `sudo openssl x509 -in /etc/udirna/web-ca.crt -noout -fingerprint -sha256`. Na iPhonu po instalaci certifikátu zapni plnou důvěru v **Nastavení → Obecné → Informace → Nastavení důvěryhodnosti certifikátu**. [Postup Apple](https://support.apple.com/en-us/102390)
- **První dávka.** V servisu ověř obě sondy podle živé odezvy, potvrď role a zkontroluj vlastní pracovní meze. V profilu Udírna založ zkušební dávku, zapiš přiložení, ukonči ji a otevři historii. Provozní meze v ukázce jsou pouze příklady nastavení přístroje.

Webový certifikát platí 397 dní od vytvoření. Po výměně certifikátu aplikace nebo IP adresy může být potřeba nové párování. Zálohuj soukromou konfiguraci a databázi, aby bylo možné obnovit stejnou identitu i historii. Viz [vlastní nastavení a údržba](USE_PI.cs.md).

[Dokumentace Raspberry Pi OS a Pythonu](https://www.raspberrypi.com/documentation/computers/os.html)

## 5. Zkontroluj samostatný provoz

Ukonči zkušební dávku. Zkontroluj, že je na stránce **Historie** uložená i událost přiložení. Potom mimo aktivní měření restartuj Pi pomocí `sudo systemctl reboot`. Po opětovném připojení ověř `systemctl is-active udirna.service avahi-daemon.service`, obě čerstvé teploty a původní historii. Odpojit můžeš i internetovou přípojku routeru. Místní síť musí zůstat v provozu.

Pokud se web po restartu neotevře, porovnej `ip -br -4 address` s adresou z instalace. Při varování o certifikátu nejprve ověř adresu, čas a otisk certifikátu. Servisní heslo zadávej jen na ověřeném webu.

## Aktualizace

Tímto postupem přejdeš z **0.3.1 na 0.3.2**, pokud jsi původní verzi instaloval podle tohoto návodu s jednotkou `udirna.service`. Zkontroluj verzi a stav služby. Jestli používáš jiné umístění nebo jinou verzi, přizpůsob kroky své instalaci.

```sh
sudo /opt/udirna/venv/bin/python -I -c 'from udirna import VERSION; print(VERSION)'
systemctl is-active udirna.service
```

Ukonči aktivní seanci. V historii si vyber dokončenou dávku s jedním přiložením pro pozdější kontrolu. Ujisti se, že máš místo na kopii prostředí, konfigurace a databáze. V domovském adresáři stáhni zdroje do nové složky. Kroky s `setup_lan init` přeskoč.

```sh
cd "$HOME" &&
git clone --depth 1 --branch v0.3.2 https://github.com/voldzi/Smoker.git Smoker-0.3.2 &&
cd Smoker-0.3.2 && pwd
```

Spusť celý blok v adresáři `Smoker-0.3.2`. Nejprve se sestaví instalační balíček a vytvoří se soukromá záloha. **Poznamenej si vypsanou cestu** pro případ návratu. Příkaz zálohy kontroluje integritu kopie SQLite. Služba se zastaví až před výměnou balíčku. Závislosti obou vydání jsou stejné.

```sh
(
  set -eu
  python3 -m venv .build
  .build/bin/python -m pip wheel --no-deps --wheel-dir dist .
  wheel="$PWD/dist/udirna_core-0.3.2-py3-none-any.whl"
  test -f "$wheel"
  python=/opt/udirna/venv/bin/python
  sudo "$python" -I -c 'from udirna import VERSION; assert VERSION == "0.3.1", VERSION'
  backup=$(sudo mktemp -d /var/backups/udirna-0.3.1.XXXXXXXX)
  echo "$backup"
  sudo cp -a /etc/udirna "$backup/config"
  sudo cp -a /opt/udirna/venv "$backup/venv"
  sudo "$python" -I -m udirna.run backup /var/lib/udirna/udirna.sqlite "$backup/history.sqlite"
  sudo systemctl stop udirna.service
  sudo "$python" -I -m pip install --no-index --no-deps "$wheel"
  sudo "$python" -I -m pip check
  sudo "$python" -I -c 'from udirna import VERSION; assert VERSION == "0.3.2", VERSION'
  sudo systemctl start udirna.service
  systemctl is-active udirna.service
)
```

Po spuštění musí být služba `active` a příkaz pro kontrolu verze musí vypsat `0.3.2`. Ověř obě živé teploty, původní ID sond a přístup z dříve spárované aplikace, pokud ji používáš. V **Historii** otevři vybranou dávku, zvol **Okolo přiložení** a případně **Celé načtené okno**. Projdi okna až do konce. Uvidíš začátek, jedno přiložení a ukončení seance. Oprava čte stávající záznamy bez migrace databáze.

### Návrat k předchozí verzi

Pokud výměna balíčku selže nebo se služba nespustí, zkontroluj `sudo journalctl -u udirna.service -n 40`. Následující blok použij jen po vytvoření úplné zálohy. V řádku `backup=` nahraď ukázkovou cestu tou, kterou vypsala aktualizace. Obnoví se pouze prostředí aplikace. Aktuální data a certifikáty zůstanou na místě.

```sh
(
  set -eu
  backup=/var/backups/udirna-0.3.1.XXXXXXXX
  sudo test -x "$backup/venv/bin/python"
  sudo test ! -e /opt/udirna/venv-failed-0.3.2
  sudo systemctl stop udirna.service
  sudo mv -T /opt/udirna/venv /opt/udirna/venv-failed-0.3.2
  sudo cp -a "$backup/venv" /opt/udirna/venv
  sudo systemctl start udirna.service
  systemctl is-active udirna.service
)
```

Znovu ověř verzi `0.3.1`, obě čerstvá měření a historii. Záloha obsahuje soukromé klíče a přístupové údaje. Uchovej ji mimo veřejný repozitář a chraň i její kopii mimo kartu. [Správa dat](USE_PI.cs.md)
