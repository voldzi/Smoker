# Smoker · Udírna na Raspberry Pi

**Dvě sondy, živé teploty a historie uzení i sauny.** Raspberry Pi měří a ukládá data i bez internetu. K obsluze stačí prohlížeč ve stejné síti.

[English](README.en.md) · [Instalace na Pi](docs/INSTALL_PI.cs.md) · [Nastavení a nápověda](docs/USE_PI.cs.md) · [Licence MIT](LICENSE)

**Raspberry Pi 0.9.0** · [Vydání a stažení](https://github.com/voldzi/Smoker/releases/tag/v0.9.0) · [Aktualizace z 0.4.0](docs/INSTALL_PI.cs.md#aktualizace) · [Ukázky na VCode](https://vcode.zeleznalady.cz/aplikace/udirna/)

Kdy bude potřeba zkontrolovat palivo? Při poklesu teploty Pi odhadne čas do dolní meze, zohlední cestu k udírně a postupně se učí, jak dlouho po přiložení trvá změna teploty. Když nemá dost údajů, nechá odhad prázdný.

![Dvě živé teploty a tlačítka pro přiložení, otevření dvířek a kontrolu paliva na servisním webu.](docs/images/monitor.cs.png)

*Web Udírny 0.9.0 se simulovanými teplotami. Přiložení a další zásahy zapisuje obsluha.*

## Co přináší 0.9.0

- **Před uzením** si ulož sestavu a až osm fází. Pi připomene čas nebo dosažení pásma. O přechodu do další fáze rozhoduješ ty.
- **Během dávky** zaznamenej přiložení, otevření dvířek nebo kontrolu s dostatkem paliva. V deníku můžeš upřesnit čas a množství dřeva.
- **Po uzení** v Historii otevři **Expert**. Porovnej průběh s minulou dávkou, zjisti, jak dlouho byla komora v pásmu, a označ výsledek, který chceš zopakovat.

![Porovnání průběhu dvou dávek pět minut před přiložením a patnáct minut po něm.](docs/images/expert.cs.png)

*Plná čára ukazuje vybranou dávku, přerušovaná minulou. Oranžová svislice označuje přiložení. [Jak číst rozbor a naplánovat další dávku](docs/USE_PI.cs.md#rozbor).*

## Co chceš udělat?

| Cíl | Kde začít |
| --- | --- |
| Projít si jednu dávku bez Raspberry Pi | [Spusť ukázku](#ukázka-bez-hardwaru) |
| Zapojit dvě sondy DS18B20 | [Zapojení, 1-Wire a instalace](docs/INSTALL_PI.cs.md) |
| Přejmenovat sondy, nastavit meze nebo přepnout na saunu | [Ovládání a profily](docs/USE_PI.cs.md) |
| Použít stávající VPN, počasí nebo Home Assistant | [Volitelné funkce a údržba](docs/USE_PI.cs.md) |
| Napsat vlastního klienta | [API pro aplikace](ios/openapi.mobile.json) · [Interní API](openapi.json) |

## Ukázka bez hardwaru

V rozbaleném adresáři s tímto README spusť příkazy v jednom terminálu na macOS nebo Linuxu. Potřebuješ Python **3.11 až 3.14** a modul `venv`. Ukázka běží pouze na tomto počítači.

```sh
python3 -m venv .venv &&
.venv/bin/python -m pip install -r requirements.lock &&
PYTHONPATH=src .venv/bin/python -m simulator.run --speed 30
```

1. Otevři [místní ukázku](http://127.0.0.1:8080/) a zadej jednorázově vygenerované servisní heslo z terminálu.
2. V **Přehledu** pojmenuj dávku a zvol **Začít měřit**. Za deset sekund skutečného času uběhne v ukázce pět minut.
3. Zvol **Přiložil jsem**, po několika odečtech měření ukonči a v **Historii** vyber její název. Uvidíš obě křivky a zaznamenanou událost. Data si můžeš stáhnout jako CSV nebo JSON.

Příkaz `Ctrl+C` simulátor zastaví. Pro uchování testovací historie mezi spuštěními přidej na konec příkazu `--directory "$HOME/.smoker-demo"`. Bez této volby je úložiště dočasné.

## Vlastní přístroj

Začni s Raspberry Pi OS Lite 64 bit, dvěma třívodičovými sondami DS18B20, odpovídajícím napájením a místní sítí. [Instalace krok za krokem](docs/INSTALL_PI.cs.md) popisuje společnou sběrnici s rezistorem, přiřazení sond, vytvoření certifikátů, ověření po restartu a první přihlášení.

- **Udírna** zaznamenává název dávky, volitelnou hmotnost, průběh teplot a zásahy. Odhad poklesu k dolní mezi se zobrazí jen při dostatku vhodných měření.
- **Sauna** sleduje dvě místa a rozlišuje seance podle profilu. Profil změň po ukončení měření.
- **Historie** ukazuje, kdy byla data dostupná. Výpadky se v grafu nepřemosťují. Naměřené hodnoty a události ukládá Pi do SQLite.

Přístroj slouží k dohledu. Oheň ani topení neovládá. Ukázkové teploty nejsou doporučením pro přípravu jídla. Elektroniku nech mimo horký prostor.

## Přístup a data

| Rozhraní | Výchozí adresa nové instalace | Přístup |
| --- | --- | --- |
| Přehled, historie, servis | `https://<IP-Pi>:8445/` | Ověřený certifikát Pi a servisní heslo |
| Doprovodné aplikace | `https://<IP-Pi>:8444` | Bonjour nebo ruční adresa a samostatné heslo aplikace |
| Interní API | `http://127.0.0.1:8765` | Pouze na Pi, vlastní token |

Web funguje samostatně. Připravované doprovodné aplikace **Udírna 1.9.0 pro iPhone a iPad (iOS a iPadOS 18+)** a **Udírna 1.9.0 pro Apple TV (tvOS 18+)** čtou stejná data z Pi. Tento repozitář obsahuje službu pro Pi, web, nástroje, ukázku MQTT a specifikace API. Aplikace pro Apple jsou samostatné. Jejich zdrojové kódy zde nejsou.

Na Pi nepotřebuješ účet ani klíč k AI. Pokud si v aplikaci pro iPhone či iPad zapneš vlastního asistenta, před odesláním dotazu zkontroluj vybrané údaje a cílovou adresu. [Průvodce Wi-Fi a soukromý QR kód](docs/INSTALL_PI.cs.md#wi-fi)

**Porty ponech v privátní síti.** Pro přístup zvenku použij vlastní VPN. Počasí je ve výchozím stavu vypnuté. Po jeho zapnutí dostává Open-Meteo souřadnice zvolené lokality. Volitelný MQTT most publikuje údaje na zvolený broker. [Záloha a správa dat](docs/USE_PI.cs.md)

## Když se něco nedaří

| Příznak | První kontrola |
| --- | --- |
| Chybí sonda | Na Pi spusť `ls -d /sys/bus/w1/devices/28-*` a porovnej obě ID se servisním nastavením. |
| Nelze zahájit dávku | V servisu potvrď pracovní teploty a ověř čerstvý odečet vnitřní sondy a dostupný zápis historie. |
| Pi se v aplikaci nenajde | Zkontroluj síť a zkus rezervovanou IP s portem 8444. Přes VPN použij adresu přímo. |
| Prohlížeč varuje před certifikátem | Ověř IP, datum, platnost a otisk místního certifikátu podle [návodu](docs/INSTALL_PI.cs.md). |

## Vývoj a testy

V prostředí z ukázky spusť testy služby a grafu. Testy grafu vyžadují Node.js 20 nebo novější. Poslední příkaz vytvoří v `dist/` zdrojový archiv s kontrolním součtem SHA-256.

```sh
.venv/bin/python -m pip install -r requirements-test.lock
.venv/bin/python -m pytest -q
node --test tests/history.test.mjs
.venv/bin/python deploy/lan/export_source.py
```

Do [hlášení problému](https://github.com/voldzi/Smoker/issues) přidej verzi, model Pi, postup a očekávaný výsledek. Vynech hesla, tokeny, soukromé klíče, konfigurační soubory i databázi.
