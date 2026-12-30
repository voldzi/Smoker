"""Přehled obou sond, ovládání měření a historie na místní síti."""

from datetime import datetime
from html import escape

from .i18n import language, text, time_zone
from .models import PROFILE_NAMES

STATE_LABELS = {
    "IDLE": "Připraveno",
    "WARMUP": "Roztápění",
    "MONITORING": "Uzení",
    "RECOVERY": "Obnova po restartu",
    "FINISHED": "Dokončeno",
}
QUALITY_LABELS = {
    "valid": "Aktuální",
    "error": "Chyba sondy",
    "stale": "Zastaralý údaj",
    "unavailable": "Čeká na měření",
}

TREND_REASONS = {
    "insufficient_samples": "Čeká na dostatek vzorků ve stejné kadenci.",
    "invalid_current_sample": "Sonda v udírně nemá čerstvou platnou hodnotu.",
    "sample_gap": "V měření je příliš dlouhá mezera.",
    "noisy_fit": "Naměřený průběh se zatím příliš mění.",
    "waiting_for_samples": "Čeká na první měření.",
}


def decimal(value: float, places=1) -> str:
    rendered = f"{value:.{places}f}"
    if rendered.startswith("-") and float(rendered) == 0:
        rendered = rendered[1:]
    return rendered.replace(".", ",") if language.get() == "cs" else rendered


def reading_card(reading: dict) -> str:
    """Zobrazí čerstvé měření a výslovně označí starší hodnoty."""
    name = escape(text(reading["name"]))
    quality = reading["quality"]
    value = reading["value_c"]
    age = reading["sample_age_s"]
    last = reading["last_known_c"]
    unit = '<span class="unit">°C</span>'
    primary = f"{decimal(value)} {unit}" if quality == "valid" and value is not None else "—"
    status = text(QUALITY_LABELS[quality])
    if reading.get("error") in {"missing_sensor", "missing_reading", "unmapped_sensor"}:
        status = text('Sonda nedostupná')
    if age is not None:
        status += text(' · před {0} s', int(age))
    secondary = text('<p class="last-known">Poslední známá hodnota {0} °C</p>', decimal(last)) if primary == "—" and last is not None else ""
    state = "available" if quality == "valid" else "unavailable"
    return (f'<section class="reading {reading["role"]} {state}"><h2>{name}</h2>'
            f'<p class="temperature">{primary}</p><p class="quality">{status}</p>{secondary}</section>')


def session_key(session: dict) -> str:
    state = "running" if session["state"] in {"WARMUP", "MONITORING"} else session["state"]
    return f'{state}:{session.get("id") or ""}'


def nav(page: str) -> str:
    links = (("monitor", text('Přehled')), ("history", text('Historie')), ("service", text('Nastavení')))
    return text('<nav class="site-nav" aria-label="Udírna">') + "".join(
        f'<a href="/{path}"{" aria-current=page" if page == path else ""}>{text(name)}</a>' for path, name in links
    ) + "</nav>"


def language_links() -> str:
    current = language.get()
    return ('<nav class="site-nav languages" aria-label="Language / Jazyk">' + "".join(
        f'<a href="?lang={code}" lang="{code}"{" aria-current=true" if current == code else ""}>{name}</a>'
        for code, name in (("cs", "Čeština"), ("en", "English"))
    ) + '</nav>')


def local_stamp(stamp: dict) -> str:
    if stamp["time_quality"] == "unverified":
        return text('Hodiny nejsou nastavené')
    date = datetime.fromisoformat(stamp["utc"].replace("Z", "+00:00")).astimezone(time_zone.get())
    return date.strftime("%d. %m. %Y %H:%M %Z" if language.get() == "cs" else "%d %b %Y %H:%M %Z")


def session_product(session: dict) -> str:
    return escape((session.get("batch") or {}).get("product") or text(PROFILE_NAMES[session.get("profile", "smoker")]))


def monitor_snapshot(status: dict, *, write=True) -> str:
    """Sestaví dvojici sond, pracovní meze a aktivní alarmy z jednoho snímku."""
    settings = status["settings"]
    session = status["session"]
    health = status["health"]
    warning = ""
    power = text({"normal": "Napájení bez potíží", "low": "Slabé napájení právě teď. Zkontroluj zdroj a kabel.",
                  "previous": "Teď bez podpětí. Od startu Pi už k němu došlo.", "limited": "Pi hlásí omezení výkonu."}.get(
                      health.get("power_state"), "Stav napájení není známý."))
    if not write:
        warning += '<p class="monitor-warning">' + text("Pouze čtení. Pro ovládání se přihlas znovu.") + '</p>'
    if not health["ambient_ready"]:
        warning += '<p class="monitor-warning">' + text("Druhá sonda nemá platný údaj.") + '</p>'
    if health.get("power_state") == "low":
        warning += ('<p class="monitor-warning voltage-detail"><strong>' + text("Nízké napětí Raspberry Pi")
                    + '</strong> ' + text("Zkontroluj napájení a kabel.") + '</p>')
        warning += '<p class="voltage-short">' + text("Nízké napětí Pi") + '</p>'
    if status["simulated"]:
        warning += text('<p class="monitor-warning">Simulovaná měření</p>')
    if not health["recording"]:
        warning += text('<p class="monitor-warning">Záznam historie je přerušen.</p>')
    if not health["time_ready"]:
        warning += text('<p class="monitor-warning">Čas zařízení není ověřen.</p>')
    alarms = [escape(text(alarm.get("display_title", alarm["title"]))) + (text(' · potvrzeno, stav trvá') if alarm["acknowledged"] else "")
              for alarm in status["alarms"].values() if alarm["phase"] == "ACTIVE"
              and not (health.get("power_state") == "low" and alarm["kind"] == "DEVICE_HEALTH"
                       and alarm.get("reason") == "undervoltage" and alarm.get("severity") != "critical")]
    alarm_list = "".join(f"<li>{alarm}</li>" for alarm in alarms)
    alarm_section = text('<section class="monitor-warning"><h2>Aktivní výstrahy</h2><ul>{0}</ul></section>', alarm_list) if alarms else ""
    if not status.get("probe_roles_confirmed") and not status["simulated"]:
        warning += text(
            '<p class="monitor-warning">Role sond čekají na potvrzení v <a '
            'href="/service#probe-settings">servisu</a>.</p>'
        )

    active_state = text(STATE_LABELS[session["state"]])
    profile = status.get("profile", "smoker")
    if profile == "sauna" and session["state"] == "MONITORING":
        active_state = text('Měření')
    cpu = health.get("cpu_temperature_c")
    cpu_label = f"{decimal(cpu)} °C" if cpu is not None else text('Nedostupná')
    elapsed = max(0, int(session["elapsed_s"]))
    forecast = status["trend"]
    trend = forecast["slope_c_min"]
    trend_label = f"{decimal(trend, 2)} °C/min" if trend is not None else text('Čeká na údaje')
    advice = status.get("fuel_advice") or {}
    estimate = advice.get("limit_min") if advice else forecast["time_to_min_min"]
    callout = ""
    if estimate is not None:
        estimate_label = text('Přibližně {0} min', decimal(estimate))
    elif forecast["unavailable_reason"]:
        estimate_label = text(TREND_REASONS.get(forecast["unavailable_reason"], "Odhad zatím není dostupný."))
    elif status["sensors"]["chamber"]["value_c"] is not None and status["sensors"]["chamber"]["value_c"] <= settings["minimum_c"]:
        estimate_label = text('Teplota už je na dolní mezi nebo pod ní.')
    else:
        estimate_label = text('Průběh zatím neukazuje pokles k dolní mezi.')
    limits = "".join(f"<dd>{title} {decimal(settings[key])} °C</dd>" for title, key in (
        (text('Dolní'), "minimum_c"), (text('Cíl'), "target_c"), (text('Horní'), "maximum_c")))
    limit_title = text('Pracovní teploty') if settings["limits_confirmed"] else text('Pracovní teploty · nepotvrzené')
    cards = "".join(reading_card(status["sensors"][role]) for role in ("chamber", "ambient"))
    smoker_facts = f'<div><dt>{limit_title}</dt>{limits}</div>' if profile == "smoker" else ""
    if profile == "smoker" and session["state"] == "WARMUP":
        smoker_facts += text('<div><dt>Kdy přiložit</dt><dd>Odhad se objeví po zahřátí.</dd></div>')
    if profile == "smoker" and session["state"] == "MONITORING":
        if any(alarm["phase"] == "ACTIVE" and alarm["severity"] == "critical" for alarm in status["alarms"].values()):
            estimate_label = text('Odhad pozastaven kvůli výstraze.')
        elif (session.get("protection_until") or 0) > status["monotonic_s"]:
            estimate_label = text('Po zásahu čeká na ustálení teploty.')
        action = advice.get("action", advice.get("state"))
        if action in {"check", "below"}:
            callout = text("Zkontroluj palivo teď.")
        if action in {"estimate", "check"} and advice.get("limit_min") is not None:
            callout = callout or text(
                "Kontrola paliva za {0}–{1} min", advice["early_min"], advice["late_min"])
            basis = text("Podle reakcí po přiložení ({0})", advice["examples"]) if advice["learned"] else text("Výchozí rezerva, zatím málo měření")
            detail = text("Cesta {0} min · reakce {1} min", advice["walk_min"], decimal(advice["response_min"]))
            if advice.get("basis") == "current":
                basis = text("Průběžný odhad, málo různých dávek")
            detail += " · " + text("Dokončené dávky {0} · reakce v této dávce {1}", advice.get("completed_batches", 0), advice.get("current_examples", 0))
            smoker_facts += f"<div data-forecast><dt>{basis}</dt><dd>{detail}</dd></div>"
        elif action in {"unavailable", "uncertain", "distant"}:
            estimate_label = text("Odhad zatím není dostupný.")
        elif advice.get("state") == "uncertain" and not forecast["unavailable_reason"]:
            estimate_label = text("Teplota se mění. Počkej na ustálení.")
        smoker_facts += (text(
            '<div data-forecast><dt>Orientačně k dolní mezi</dt><dd>{0}</dd></div><div><dt>Trend '
            'uvnitř</dt><dd>{1}</dd></div>',
            estimate_label,
            trend_label
        ))
    last_refuel = ""
    if session.get("last_refuel"):
        last = session["last_refuel"]
        stamp = local_stamp(last)
        if last.get("session_elapsed_s") is not None and not session.get("unknown_gap") and session["state"] in {"WARMUP", "MONITORING"}:
            m, s = divmod(max(0, int(session["elapsed_s"] - last["session_elapsed_s"])), 60)
            stamp = text("Před {0} min {1} s", m, s)
        last_refuel = text('<div><dt>Poslední přiložení</dt><dd>{0}</dd></div>', stamp)
    if session["id"] is not None:
        hours, remainder = divmod(elapsed, 3600)
        minutes, seconds = divmod(remainder, 60)
        active_state += f" · {hours:d}:{minutes:02d}:{seconds:02d}"

    def fact(label, value):
        return f"<div><dt>{text(label)}</dt><dd>{value}</dd></div>"

    if aux := status.get("extras"):
        for key, label, unit in (("core_c","Jádro","°C"),("firebox_c","Topeniště","°C"),("humidity_pct","Vlhkost","%"),
                                 ("power_w","Příkon","W"),("remaining_wh","Zbývající energie","Wh"),("voltage_v","Napětí","V")):
            if key in aux:
                smoker_facts += fact(label, f'{decimal(aux[key])} {unit}')
    elif status.get("extras") is not None:
        smoker_facts += fact("Další čidla",text("Chybí čerstvé údaje."))
    if sauna := status.get("sauna"):
        info = text("Cíl {0} °C",decimal(sauna["goal"]))
        if sauna.get("eta_min") is not None:
            info += " · " + text("Přibližně {0} min", decimal(sauna["eta_min"]))
        if sauna.get("reached_s") is not None:
            info += " · " + text("Zahřátí za {0} min",decimal(sauna["reached_s"]/60))
        smoker_facts += fact("Sauna", info)
        for key,label,unit in (("delta","Rozdíl sond","°C"), ("loss","Pokles po otevření","°C"), ("return_s","Návrat","s")):
            if sauna.get(key) is not None:
                smoker_facts += fact(label, f'{decimal(sauna[key])} {unit}')
    if stage := session.get("stage"):
        progress = text("Zkontroluj fázi") if stage["ready"] else text("Do kontroly {0} min", decimal(stage["left_s"]/60))
        smoker_facts = fact("Fáze", f'{stage["index"]+1}/{stage["count"]} · {escape(stage["name"])} · {stage["lower"]}–{stage["upper"]} °C · {progress}') + smoker_facts
    facts = (fact("Dávka" if profile == "smoker" else "Měření", active_state) + fact("Napájení Pi", power) + last_refuel + smoker_facts
             + fact("Teplota procesoru Pi", cpu_label) + fact("Interval snímání", f'{settings["interval_s"]} s'))
    if callout:
        callout = f'<strong class="advice" data-forecast>{callout}</strong>'
    ttl = max(0, advice.get("expires_at_s", 0) - status["monotonic_s"])
    return (f'<div data-ttl="{ttl}" data-write="{int(write)}" data-session-key="{profile}:{session_key(session)}" data-ready="{int(status["health"]["session_start_ready"])}">{alarm_section}{callout}{warning}'
            f'<div class="readings">{cards}</div>'
            f'<dl class="monitor-facts">{facts}</dl></div>')


def session_controls(status: dict) -> str:
    session = status["session"]
    identifier = session["id"] or ""
    profile = status.get("profile", "smoker")
    state = session["state"]
    active = state in {"WARMUP", "MONITORING", "RECOVERY"}
    can_start = status["health"]["session_start_ready"]
    heading = (text('Aktivní dávka') if active else text('Poslední dokončená dávka')) if identifier else text('Dávka')
    title = session_product(session)
    if profile == "sauna":
        heading = text("Měření v sauně") if active or not identifier else text("Poslední dokončené měření")
    form = f'<section id="session-controls" aria-labelledby="session-title"><h2 id="session-title">{heading}</h2>'
    stage = session.get("stage")
    if stage and stage["index"]+1 < stage["count"] and state != "RECOVERY":
        form += f'<button type="button" id="advance" data-phase="{stage["index"]}" data-session="{identifier}">{text("Další fáze")}</button>'
    if identifier and profile != "sauna":
        form += f'<p><strong>{title}</strong></p>'
    if state == "FINISHED":
        form += f'<a class="action" href="/history">{text("Uloženo · otevřít výsledek")}</a>'
    if not active and profile == "smoker":
        form += (text(
            '<h3>Nová dávka</h3><label for="batch-product">Co budeš udit?</label><input id="batch-product" '
            'maxlength="80" required autocomplete="off"><details><summary>Volitelné údaje '
            'dávky</summary><label for="batch-mass">Hmotnost (kg)</label><input type="number" step="any" '
            'min="0.001" max="500" id="batch-mass"><label for="batch-minutes">Kontrola za (min)</label><input '
            'type="number" step="1" min="1" max="10080" id="batch-minutes"><label '
            'for="batch-note">Poznámka</label><input id="batch-note" maxlength="240"></details>'
        ))
    actions = [("finish", text('Ukončit měření'))] if active else [("start", text('Začít měřit'))]
    if state == "RECOVERY":
        actions.insert(0, ("resume", text('Pokračovat v měření')))
    elif active and profile == "sauna":
        actions.insert(0, ("door", text("Otevřel jsem dvířka")))
    elif active and profile == "smoker":
        actions[:0] = [("refuel", text('Přiložil jsem')), ("door", text('Otevřel jsem dvířka')), ("enough", text("Paliva je dost"))]
    form += '<div class="history-controls">'
    for action, label in actions:
        disabled = ' disabled data-unavailable="true"' if action == "start" and not can_start else ""
        primary = ' class="primary"' if action in {"start", "refuel", "resume"} else ""
        form += f'<button type="button" data-session-action="{action}" data-session-id="{identifier}"{primary}{disabled}>{label}</button>'
    if not active:
        reason = text('Před zahájením musí Pi zaznamenávat historii a mít aktuální vnitřní sondu.')
        if profile == "smoker" and not status["settings"]["limits_confirmed"]:
            reason = f'<a href="/service#limits">{text("Potvrď pracovní teploty v servisu.")}</a>'
        form += f'<p id="start-reason"{" hidden" if can_start else ""}>{reason}</p>'
    return (form + text(
        '</div><p id="session-result" role="status" tabindex="-1"></p><dialog '
        'id="finish-dialog"><p>Ukončit měření {0}? Historie zůstane uložená.</p><form method="dialog" '
        'class="history-controls"><button value="cancel" autofocus>Zrušit</button><button '
        'value="finish">Ukončit a uložit</button></form></dialog></section>',
        title
    ))


def monitor_page(status: dict, *, write=True, observing=False) -> str:
    """Vytvoří přehled a ovládání oddělené od automaticky obnovovaného měření."""
    profile = text(PROFILE_NAMES[status.get("profile", "smoker")])
    controls = session_controls(status) if write else '<section id="session-controls"><dialog id="finish-dialog"></dialog></section>'
    if status["session"]["state"] in {"WARMUP", "MONITORING"}:
        label = text("Ukončit dlouhé sledování") if observing else text("Sledovat do konce dávky bez dalšího přihlášení")
        controls += f'<button type="button" id="observe" data-enabled="{int(observing)}">{label}</button><p>' + text("Po 30 min pouze čtení, nejdéle 18 hodin. Použij jen na vlastním zařízení.") + '</p>'
    if write:
        controls += f'<details id="guide"><summary>{text("Moje sestava a postup")}</summary></details>'
    if write and status["session"]["id"]:
        controls += f'<details id="expert" data-session="{status["session"]["id"]}"><summary>Expert · {text("Rozbor a deník")}</summary></details>'
    return (page_header("monitor", text("Přehled teplot"), "service.js", profile)
            + '<p id="monitor-connection" role="status"></p><div id="monitor-snapshot">'
            + monitor_snapshot(status, write=write)
            + f'</div><a id="reload-controls" href="/monitor" hidden>{text("Načíst aktuální ovládání")}</a>'
            + controls
            + '<label id="voltage-setting" hidden><input id="quiet-voltage" type="checkbox"> '
            + text("Zobrazovat jen stručné upozornění na podpětí v tomto prohlížeči") + '</label>'
            + '<form method="get" action="/monitor" class="refresh">'
            + f'<button id="monitor-refresh">{text("Obnovit teploty")}</button></form></main></html>')


def page_header(page: str, heading: str, script: str, profile: str = "") -> str:
    badge = f'<span class="profile">{profile}</span>' if profile else ""
    return (f'<!doctype html><html lang="{language.get()}"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Udírna · {heading}</title><link rel="stylesheet" href="/service.css">'
            f'<script src="/language.js" defer></script><script src="/{script}" defer></script><script src="/expert.js" defer></script>'
            f'<main class="{page}"><header>{nav(page)}{language_links()}'
            f'<h1>{heading}</h1>{badge}</header>')


def history_page(sessions: list[dict], selected: str | None) -> str:
    return page_header("history", text("Historie"), "history.js") + history_panel(sessions, selected) + '</main></html>'


def history_panel(sessions: list[dict], selected: str | None) -> str:
    """Připraví ovládání historie, data se načítají po omezených stránkách."""
    choices = []
    for index, session in enumerate(sessions, start=1):
        start = session["started"]
        identifier = escape(session["id"], quote=True)
        label = local_stamp(start) if start["time_quality"] != "unverified" else text('Záznam {0} · čas neověřen', index)
        mark = " selected" if session["id"] == selected else ""
        choices.append(f'<option data-profile="{session.get("profile", "smoker")}" data-state="{session["state"]}" value="{identifier}"{mark}>{session_product(session)} · {label} · {text(STATE_LABELS[session["state"]])}</option>')
    if not choices:
        return (text(
            '<section><h2>Historie měření</h2><p>Zatím nejsou uložená žádná měření.</p><p><a '
            'href="/history">Načíst seznam měření znovu</a></p></section>'
        ))
    return f"""
<section id="session-history">
  <label for="history-session">{text("Měření")}</label>
  <select id="history-session" aria-describedby="history-selection">{"".join(choices)}</select>
  <p id="history-selection"></p>
  <details id="expert"><summary>Expert · {text("Rozbor a deník")}</summary></details>
  <div class="history-controls">
    <button id="history-reload">{text("Obnovit historii")}</button>
  </div>
  <p id="history-state" role="status"></p>
  <div id="history-window" hidden>
    <p class="history-legend"><span class="legend-chamber">{text("V udírně · plná")}</span>
      <span class="legend-ambient">{text("Venku · čárkovaná")}</span></p>
    <svg id="history-chart" viewBox="0 0 620 260" role="img" aria-label="{text("Vývoj teplot obou sond")}"></svg>
    <p class="hint">{text("Čas od zahájení. Mezery mezi úseky značí chybějící údaje. Svislá značka ukazuje událost.")}</p>
    <div id="history-stats"></div>
    <div class="history-controls">
      <button id="history-whole">{text("Celá dávka")}</button>
      <button id="history-recent">{text("Posledních 30 minut")}</button>
      <button id="history-refuel">{text("Okolo přiložení")}</button>
    </div>
    <details><summary>{text("Vlastní rozsah grafu")}</summary>
      <fieldset><legend>{text("Čas v zobrazeném okně")}</legend>
        <label for="history-from">{text("Od")} <output id="history-from-label"></output></label>
        <input id="history-from" type="range" min="0" value="0">
        <label for="history-to">{text("Do")} <output id="history-to-label"></output></label>
        <input id="history-to" type="range" min="0">
      </fieldset>
    </details>
    <h2>{text("Zásahy a alarmy v okně")}</h2>
    <ul id="history-events"></ul>
  </div>
  <div class="history-controls exports">
    <a id="history-export" hidden>{text("Stáhnout CSV")}</a>
    <a id="history-export-json" hidden>{text("Stáhnout JSON")}</a>
  </div>
</section>"""


def event_windows(samples: list[dict], before: dict | None, end: dict | None):
    """Vymezí stránku po bootech a zahrne zásah mezi stránkami nebo za posledním vzorkem."""
    windows: dict[str, tuple[float, float]] = {}
    for stamp in (before, *samples, end):
        if not stamp or not stamp.get("boot_id") or stamp.get("monotonic_s") is None:
            continue
        boot, time = stamp["boot_id"], stamp["monotonic_s"]
        start, stop = windows.get(boot, (time, time))
        windows[boot] = (min(start, time), max(stop, time))
    return windows
