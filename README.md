# Smoker · Udírna na Raspberry Pi

**Dvě sondy, živé teploty a historie uzení i sauny.** Raspberry Pi měří a ukládá data i bez internetu. K obsluze stačí prohlížeč ve stejné síti.

[English](README.en.md) · [Instalace na Pi](docs/INSTALL_PI.cs.md) · [Nastavení a nápověda](docs/USE_PI.cs.md) · [Licence MIT](LICENSE)

**[Verze 0.3.2](https://github.com/voldzi/Smoker/releases/tag/v0.3.2)** · [Aktualizace z 0.3.1](docs/INSTALL_PI.cs.md#aktualizace)

Webová historie teď ukáže konec seance i tehdy, když ho Pi zapsalo až po zastavení časomíry. Oprava platí také pro starší dávky. Uložené teploty, přiřazení sond a párování zůstávají zachované.

![Český přehled testovací dávky Pastrami. Obě sondy, stáří měření, záznam přiložení a pracovní teploty.](docs/images/monitor.cs.png)

*Web přímo ze simulátoru. Simulátor má záměrně neověřený kalendářní čas, délku seance měří nezávisle.*

## Co chceš udělat?

| Cíl | Kde začít |
| --- | --- |
| Projít si jednu dávku bez Raspberry Pi | [Spusť ukázku](#ukázka-bez-hardwaru) |
| Zapojit dvě sondy DS18B20 | [Zapojení, 1-Wire a instalace](docs/INSTALL_PI.cs.md) |
| Přejmenovat sondy, nastavit meze nebo přepnout na saunu | [Ovládání a profily](docs/USE_PI.cs.md) |
| Použít stávající VPN, počasí nebo Home Assistant | [Volitelné funkce a údržba](docs/USE_PI.cs.md) |
| Napsat vlastního klienta | [API pro aplikace](ios/openapi.mobile.json) · [Interní API](openapi.json) |

## Ukázka bez hardwaru

Na macOS nebo Linuxu potřebuješ Git, Python **3.11 až 3.14** a modul `venv`. Příkazy spusť ve stejném terminálu. Simulátor naslouchá jen na tomto počítači.

```sh
git clone --depth 1 --branch v0.3.2 https://github.com/voldzi/Smoker.git Smoker-0.3.2 &&
cd Smoker-0.3.2 &&
python3 -m venv .venv &&
.venv/bin/python -m pip install -r requirements.lock &&
PYTHONPATH=src .venv/bin/python -m simulator.run --speed 30
```

1. Otevři [místní ukázku](http://127.0.0.1:8080/) a zadej jednorázově vygenerované servisní heslo z terminálu.
2. V **Přehledu** pojmenuj dávku a zahaj seanci. Za deset sekund skutečného času uběhne v ukázce pět minut.
3. Zvol **Přiložil jsem**, po několika odečtech seanci ukonči a v **Historii** vyber její název. Uvidíš obě křivky a zaznamenanou událost. Data si můžeš stáhnout jako CSV nebo JSON.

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

Web funguje samostatně. Doprovodné aplikace pro iPhone (iOS 18+) a Apple TV (tvOS 18+) používají stejná data. Tento repozitář obsahuje službu pro Pi, web, nástroje, ukázku MQTT a specifikace API. Zdrojové kódy klientů Apple jsou vedené samostatně.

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
