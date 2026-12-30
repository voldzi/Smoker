# Obsluha a vlastní nastavení

[English](USE_PI.en.md) · [Instalace](INSTALL_PI.cs.md)

Jazyk servisního webu přepneš v záhlaví. iPhone, iPad a Apple TV používají jazyk vybraný pro aplikaci nebo systém.

## Teploty, dávky a historie

Přepínej profil **Udírna** nebo **Sauna** po ukončení rozpracované seance. Role a názvy sond upravíš v servisním webu. Pro změnu role sleduj živou odezvu každé sondy zvlášť. V profilu Udírna lze nastavit dolní, cílovou a horní teplotu, předstih odhadu a dobu na ustálení po zásahu.

1. Zahaj dávku v přehledu. Aplikace nabízejí katalog výrobků i vlastní název. Hmotnost nebo čas kontroly jsou volitelné.
2. Během dávky zaznamenej přiložení nebo otevření dvířek. Provozní odhad vychází z průběhu teploty a nastavených mezí. Pi při zapnutém počasí vyhodnocuje i druhý, pokusný odhad podle podobných seancí. Ten slouží k porovnání přesnosti a nemění provozní upozornění.
3. Dávku ukonči a otevři historii. Sonda se při ztrátě odečtu zobrazí jako nedostupná. U přerušení měření zůstane mezera v grafu.

Web nabízí CSV a JSON. Na iPhonu a iPadu lze sdílet CSV. Apple TV zobrazuje souhrn, graf a události. Oznámení ze standardní aplikace pro iOS a iPadOS fungují při otevřené aplikaci a živém spojení s Pi.

## Než přiložíš

- Zkontroluj čerstvost obou teplot a napájení. Aktuální podpětí a starší výpadek mají odlišné hlášení. Bez diagnostiky zůstane stav neznámý. Z USB napájení nelze vyčíst zbývající hodiny powerbanky.
- Pokud nevíš, která sonda je která, mimo dávku spusť rozpoznání. Zahřej v dlani jen jednu studenou sondu. Pi porovná odezvu s druhou sondou. Návrh vždy zkontroluj a potvrď. U horké sondy počkej, až vychladne.
- **Předstih upozornění** určuje, kolik minut před odhadovaným poklesem k dolní mezi se má ozvat upozornění. **Cesta k udírně** je doba, kterou potřebuješ na cestu. **Pauza po přiložení nebo otevření** dává teplotě čas se ustálit.
- Během stabilního ochlazování Pi odhaduje vhodnou dobu kontroly paliva. Počítá s cestou a reakcí po přiložení. Zpočátku používá pětiminutovou rezervu na reakci. Až získá alespoň tři spolehlivé srovnatelné odezvy, začne používat jejich medián. Zaznamenej skutečný čas přiložení. Další zásah nebo výpadek sondy může učení přerušit.
- Na webu otevři **Nastavení → Pokročilé → Přesnost odhadů**. Uvidíš, o kolik minut se oba výpočty v průměru spletly. Dosažení dolní meze a reakce po přiložení se hodnotí zvlášť. Po přiložení už nelze ověřit, kdy by teplota bez zásahu klesla. Kvůli statistikám přiložení neodkládej.
- **Okolo přiložení** ukáže pět minut před posledním přiložením i po něm. **Celá dávka** vrátí celý rozsah. Zjednodušený graf zachovává krajní hodnoty. Souhrn používá platná měření.
- Na soukromém zařízení lze během jedné dávky zapnout dlouhé sledování webu. Po 30 minutách je přístup jen pro čtení, maximálně 18 hodin. Pro změnu se přihlas znovu. Na podporovaném Pi najdeš po ukončení měření v Nastavení samostatné potvrzené vypnutí. Běžná instalace bez systémové správy tlačítko nenabízí.

### Telefon a televize

Apple TV během živé dávky na přehledu potlačuje spořič, pokud ponecháš tuto možnost zapnutou. Po minutě nečinnosti utlumí ovládací prvky. Alarm je znovu zvýrazní. V historii, na pozadí nebo při delším výpadku spojení opět rozhoduje systém.

### Napájení, hodiny a profil Sauna

Při podpětí zkontroluj zdroj a kabel. Na iPhonu nebo iPadu zvol **Nastavení → Napájení Pi → Ztišit podpětí**, na Apple TV **Nastavení → Zařízení → Ztišit podpětí na této TV**. Na webu je pod přehledem teplot volba pro stručné upozornění. Každé zařízení nebo prohlížeč má vlastní volbu. Malý ukazatel, diagnostika a ostatní alarmy zůstávají. Stejnou volbou obnovíš plné upozornění.

Systémová synchronizace na Raspberry Pi OS probíhá přes službu `systemd-timesyncd`. Po startu jí dej čas na spojení s časovým serverem. Příkaz `timedatectl status` ukáže stav synchronizace a časové pásmo. Pokud je Pi offline a nabízí ruční nastavení, předej mu čas z telefonu. Starší neověřené údaje tím nezměníš.

Po ukončení měření můžeš změnit společný profil pro všechna připojená zařízení. **Sauna** ukazuje dvě teploty a jejich rozdíl. Po spuštění rovnou zaznamenává měření. Předchozí historie zůstane uložená. V Sauně chybí hlídání horní teplotní meze, přikládání, jeho předpověď i asistent pro uzení. Pro ochranu před přehřátím použij samostatné zabezpečení sauny.

### Volitelná AI na iPhonu a iPadu

Výchozí stav je vypnuto. Pi samo počítá odhad i alarmy.

1. V **Nastavení → Volitelná AI** zvol **Použít adresu OpenAI** nebo zadej HTTPS adresu důvěryhodné brány končící na `/chat/completions`. Použij vlastní klíč určený pro tuto službu. Přihlášení do ChatGPT nebo Codexu samo nestačí.
2. Klepni na **Načíst dostupné modely**. Poskytovatel dostane klíč pro ověření, bez měření. Vyber textový model podporující Chat Completions. Pokud seznam chybí, napiš název ručně. Zvol **Odeslat zkušební dotaz bez měření** a po úspěšné zkoušce **Uložit a zapnout**. Klíč zůstane v Klíčence zařízení, v nastavení ho můžeš odstranit.
3. Při chladnutí s platným odhadem nebo v úplné historii ukončeného uzení otevři **Co je důležité? · AI**. Zkontroluj cílovou adresu a souhrn, pak klepni na **Odeslat jednou**. Asistent vybírá jedno vysvětlení z ověřených údajů. Ke každému dalšímu odeslání je potřeba nové potvrzení. Poskytovatel může požadavek uložit a zpoplatnit.

[Připojení Wi-Fi](INSTALL_PI.cs.md#wi-fi)

### Větší displej a iPhone Duo

Na iPadu a otevřeném Duu máš při dostatečné šířce vedle teplot i ovládání a poslední měření. V úzkém okně se obsah řadí pod sebe. V historii vyber místo v grafu dotykem nebo ukazatelem. S klávesnicí zkus ⌘← a ⌘→.

Na iPhonu Duo s iOS 27.1 nebo novějším pootevři telefon jako knihu, případně ho polož na stůl jako malý notebook. Ve stolní poloze sleduj teploty nebo graf nahoře a dole ovládej měření nebo procházej vzorky. Po složení zůstane vybraný bod historie i rozepsaná dávka.

## Rozbor

Pro rozbor a deník použij Pi 0.9.0 a na iPhonu, iPadu nebo Apple TV verzi 1.9.0. Starší vydání nemusí mít všechny uvedené volby.

1. **Před první dávkou** otevři na webu Přehled teplot → Moje sestava a postup, v aplikaci Nastavení → Sestava a postup. Vyplň obvyklé palivo a umístění sond. Jestli chceš připomínky, přidej až osm fází. U každé vyber čas, dosažení pásma nebo obě podmínky. Ulož verzi ještě před začátkem. Seance si ponechá kopii postupu. Další fázi vždy potvrdíš ručně. Výstražné meze platí samostatně.
2. **Při kontrole** zvol Přiložil jsem, Otevřel jsem dvířka nebo Paliva je dost. Poslední možnost zapíše výsledek kontroly a ponechá alarmy v platnosti. Při hlášení „Zkontroluj palivo teď“ zkontroluj situaci na místě. Pi počítá zvlášť čas k dolní mezi, dobu cesty a odezvu po přiložení.
3. **Po přiložení** otevři Rozbor a deník a vyber zápis. Doplň množství, dřevo, tah nebo skutečný čas v sekundách od začátku. Čas smíš posunout zpět až k začátku dávky. Když opravíš čas nebo označíš zápis za chybný, Pi ponechá původní událost v historii a vyřadí tuto dávku z učení. Při souběžné úpravě načti aktuální deník a zkontroluj změny.
4. **Po ukončení** otevři Historii, rozbor a volbu Expert. Na webu rozbal Expert přímo u dávky. Vyber vzor ze stejného profilu a porovnej celý průběh nebo stejné pořadí přiložení. Čas nula v detailu znamená přiložení. Vidíš pět minut před ním a až patnáct minut po něm. Další zásah může výsledek ovlivnit. Přerušené a krátké záznamy jsou označené.
5. **Příště** využij hodnocení Zopakoval bych. Po třech úplných, kladně hodnocených dávkách stejného výrobku, verze sestavy a stejných vyplněných rozměrů a hmotnosti můžeš zadat požadovaný čas dokončení. Rozbor odečte medián a pro větší rezervu také nejdelší minulou dobu. Jde o časový plán. Teplota v komoře sama nepotvrzuje prohřátí výrobku.

**Jak číst výsledky.** Zahřívání je oddělené od sledování. Podíl v pásmu se počítá z času s měřením, pokrytí z celé sledované doby. Proto může rozbor uvést 100 % v pásmu při neúplném pokrytí. Odchylka v °C·min sčítá velikost i délku výkyvů. Čára se při výpadku přeruší. Pomlčka znamená chybějící údaj. Když se během dávky změní meze, rozbor uvádí původní nastavení a upozorní na změnu. Předání oznámení systému samo nepotvrzuje, že se zobrazilo na telefonu.

**Osobní odhad.** Pi vedle běžného doporučení zkouší další výpočet. Potřebuje nejméně šest různých dokončených srovnatelných dávek s vyhodnotitelnou odezvou. Příliš rozdílné výsledky odhad zastaví. Chyby obou výpočtů se porovnávají na stejných případech. Zkušební výpočet neřídí výstrahy.

**Otázky na iPhonu a iPadu.** V rozboru fungují Vysvětli, Porovnej a Příště také místně. Po zapnutí volitelné AI můžeš dotaz napsat nebo použít diktování systémové klávesnice. Před odesláním zkontroluj adresu, vlastní text a vybrané údaje. Odstraň osobní údaje. Poskytovatel vybírá mezi ověřovanými podklady. Číselné výsledky počítá aplikace. Text ke sdílení s ostatními spárovanými zařízeními ulož ručně na Pi. Návrh fází z poznámky před uložením zkontroluj včetně všech časů a mezí.

**Sauna.** Nastav názvy horní a dolní sondy a cílovou teplotu horní sondy. Přehled sleduje rozdíl teplot, dosažení cíle, pokles po otevření a dobu návratu. Když chybí dostatečný trend nebo podobné záznamy, čas zahřátí zůstane prázdný. Tento profil nepoužívá přikládání ani hodnocení uzenin.

### Další čidla pro pokročilé

Původní dvě sondy fungují samostatně. Volbu **Další čidla z Pi** zapni jen s vlastním místním zdrojem měření. Zdroj musí vytvořit čitelný běžný soubor `/run/udirna-extras/readings.json` a aktualizovat ho atomickou výměnou. Použij UTF-8, nejvýše 4096 bajtů a v poli `timestamp` aktuální čas Unix v sekundách. Příklad formátu má záměrně staré časové razítko.

```json
{"timestamp":1700000000,"door_open":false,"core_c":54.1,"firebox_c":178,"humidity_pct":55,"voltage_v":5.06,"power_w":4.2,"remaining_wh":37}
```

Posílej pouze skutečně změřená pole. Pi vyžaduje ověřený čas a data nejvýše 20 sekund stará. Přechod zavřeno → otevřeno vyžaduje po dvou různě časovaných odečtech každého stavu. V sauně se teploty jádra a topeniště nepoužívají. Integrace jen čte data. Sama neinstaluje ovladač, nemění piny a neměří zbývající kapacitu běžné USB powerbanky.

## Místní síť a VPN

Služba naslouchá na IP adrese zvolené při instalaci. Servisní web v **Povolených sítích** umožňuje přidat klientskou podsíť již spravované VPN. Změnu prováděj z domácí sítě. Přes VPN použij ručně zadanou nebo uloženou IP adresu Pi. Web i API mají vlastní ověření přístupu. Vzdálený přístup veď přes VPN a porty nech jen v privátní síti.

Při použití na cestách stačí místní síť pro Pi a klienty. Wi‑Fi router může fungovat bez internetového připojení. Povol vzájemný provoz mezi zařízeními. Při změně adresy uprav konfiguraci a certifikáty pro novou adresu.

## Volitelné počasí

Nová instalace začíná s volbou `"weather": "off"` v `/etc/udirna/runtime.json`. Po aktivaci na Pi nastav lokalitu na servisním webu. Pi posílá zadané souřadnice Open-Meteo. Použitá data jsou výsledkem meteorologického modelu.

- Pro osobní nekomerční použití nastav `"weather": "personal"`, pokud splňuješ podmínky bezplatného API.
- Pro vlastní placený přístup nastav `"weather": "customer"` a `"weather_key_file"` na absolutní cestu k souboru s API klíčem. Soubor ponech čitelný jen správcem a účtem služby. Potom restartuj `udirna.service`.

Standardní vydání pro iPhone a iPad čte údaje o počasí z Pi. Při vypnutém sběru přístroj dál měří a ukládá historii. [Podmínky Open-Meteo](https://open-meteo.com/en/terms) · [Vlastní placený přístup](https://open-meteo.com/en/pricing)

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

Pro přechod z 0.4.0 na 0.9.0 použij [postup se zálohou, kontrolou a návratem](INSTALL_PI.cs.md#aktualizace).

Mimo aktivní dávku zastav službu, nainstaluj nové vydání do stávajícího prostředí a službu znovu spusť. Pro návrat použij archiv předchozího vydání. Při obnově samotné databáze službu nejprve zastav a odděleně zachovej její poslední data. Do veřejných hlášení problémů patří verze, popis a relevantní stav. Konfigurace obsahující hesla, klíče a zálohu historie patří do soukromého úložiště.
