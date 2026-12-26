# Obsluha a vlastní nastavení

[English](USE_PI.en.md) · [Instalace](INSTALL_PI.cs.md)

Jazyk servisního webu přepneš v záhlaví. iPhone a Apple TV používají jazyk vybraný pro aplikaci nebo systém.

## Teploty, dávky a historie

Přepínej profil **Udírna** nebo **Sauna** po ukončení rozpracované seance. Role a názvy sond upravíš v servisním webu. Pro změnu role sleduj živou odezvu každé sondy zvlášť. V profilu Udírna lze nastavit dolní, cílovou a horní teplotu, předstih odhadu a dobu na ustálení po zásahu.

1. Zahaj dávku v přehledu. Aplikace nabízejí katalog výrobků i vlastní název. Hmotnost nebo čas kontroly jsou volitelné.
2. Během dávky zaznamenej přiložení nebo otevření dvířek. Provozní odhad vychází z průběhu teploty a nastavených mezí. Pi při zapnutém počasí vyhodnocuje i druhý, pokusný odhad podle podobných seancí. Ten slouží k porovnání přesnosti a nemění provozní upozornění.
3. Dávku ukonči a otevři historii. Sonda se při ztrátě odečtu zobrazí jako nedostupná. U přerušení měření zůstane mezera v grafu.

Web nabízí CSV a JSON. iPhone umí sdílet CSV. Apple TV zobrazuje souhrn, graf a události. Oznámení ze standardní iPhone aplikace fungují při otevřené aplikaci a živém spojení s Pi.

## Místní síť a VPN

Služba naslouchá na IP adrese zvolené při instalaci. Servisní web v **Povolených sítích** umožňuje přidat klientskou podsíť již spravované VPN. Změnu prováděj z domácí sítě. Přes VPN použij ručně zadanou nebo uloženou IP adresu Pi. Web i API mají vlastní ověření přístupu. Vzdálený přístup veď přes VPN a porty nech jen v privátní síti.

Při použití na cestách stačí místní síť pro Pi a klienty. Wi‑Fi router může fungovat bez internetového připojení. Povol vzájemný provoz mezi zařízeními. Při změně adresy uprav konfiguraci a certifikáty pro novou adresu.

## Volitelné počasí

Nová instalace začíná s volbou `"weather": "off"` v `/etc/udirna/runtime.json`. Po aktivaci na Pi nastav lokalitu na servisním webu. Pi posílá zadané souřadnice Open-Meteo. Použitá data jsou výsledkem meteorologického modelu.

- Pro osobní nekomerční použití nastav `"weather": "personal"`, pokud splňuješ podmínky bezplatného API.
- Pro vlastní placený přístup nastav `"weather": "customer"` a `"weather_key_file"` na absolutní cestu k souboru s API klíčem. Soubor ponech čitelný jen správcem a účtem služby. Potom restartuj `udirna.service`.

Standardní vydání pro iPhone čte údaje o počasí z Pi. Při vypnutém sběru přístroj dál měří a ukládá historii. [Podmínky Open-Meteo](https://open-meteo.com/en/terms) · [Vlastní placený přístup](https://open-meteo.com/en/pricing)

## Volitelný Home Assistant

Pro MQTT discovery použij uživatelsky spravovaný broker. Na Pi nainstaluj závislosti a zkopíruj ukázku do soukromé konfigurace. Zadej vlastní identifikátor zařízení, adresu brokeru a jeho přihlašovací údaje. Pro spojení mimo důvěryhodnou místní síť použij TLS a existující privátní trasu.

```sh
sudo /opt/udirna/venv/bin/python -m pip install -r deploy/ios-pi/mqtt-requirements.lock
sudo install -m 0600 deploy/ios-pi/mqtt.example.json /etc/udirna/mqtt.json
sudoedit /etc/udirna/mqtt.json
sudo /opt/udirna/venv/bin/python deploy/ios-pi/mqtt_bridge.py /etc/udirna/mqtt.json /etc/udirna/runtime.json
```

Po zkušebním ověření použij svou běžnou správu služeb. Bridge čte stav z interního loopback API na Pi. MQTT zařízení pro Saunu a Udírnu mají vlastní identity a aktuální hodnoty publikuje jen aktivní profil. Volitelným polem `"language": "en"` lze zvolit anglické názvy entit.

## Záloha, aktualizace a retence

Seznam nabízí posledních 50 seancí. Starší seance zůstávají v databázi, dokud ji správce nenahradí nebo neodstraní. Vzorky mimo seance Pi průběžně promazává. Během měření sleduj volné místo. Pod 128 MiB se může objevit výstraha a pod 64 MiB se zápis vzorků pozastaví. Vzniklou mezeru nelze zpětně dopočítat.

Databáze je standardně v `/var/lib/udirna/udirna.sqlite`. Historie je místní a zůstává pod správou majitele Pi. Prázdná nová databáze znamená novou historii. Konfiguraci a databázi zálohuj do neveřejného úložiště.

```sh
sudo /opt/udirna/venv/bin/python -m udirna.run backup \
  /var/lib/udirna/udirna.sqlite /var/backups/udirna-before-update.sqlite
```

Příkaz kontroluje integritu kopie pomocí SQLite. Při dalším spuštění stejný cíl přepíše, proto použij pro každou zálohu vlastní název. Uchovej i chráněnou kopii adresáře `/etc/udirna` mimo kartu. Pro ověření obnovy pracuj s kopií v odděleném prostředí.

Pro přechod z 0.3.1 na 0.3.2 použij [postup se zálohou, kontrolou a návratem](INSTALL_PI.cs.md#aktualizace).

Mimo aktivní dávku zastav službu, nainstaluj nové vydání do stávajícího prostředí a službu znovu spusť. Pro návrat použij archiv předchozího vydání. Při obnově samotné databáze službu nejprve zastav a odděleně zachovej její poslední data. Do veřejných hlášení problémů patří verze, popis a relevantní stav. Konfigurace obsahující hesla, klíče a zálohu historie patří do soukromého úložiště.
