/** Historie načítá nejvýš jedno okno vzorků a omezený počet událostí. */
const webLocale = globalThis.udirnaLocale ?? {};
const tr = (message) => webLocale.messages?.[message] ?? message;
const historyRoles = ["chamber", "ambient"];
const historyEventLabels = {
  session_started: tr("Začátek měření"), monitoring_started: tr("Začátek sledování"),
  session_finished: tr("Ukončení měření"), session_recovery: tr("Obnova po restartu"),
  session_resumed: tr("Pokračování měření"), alarm_active: tr("Alarm"), alarm_resolved: tr("Alarm odezněl"),
  alarm_acknowledged: tr("Potvrzení alarmu"), alarm_reason_changed: tr("Důvod alarmu se změnil"),
  settings_changed: tr("Změna nastavení"), sensor_read_error: tr("Chyba sondy"),
  measurement_cycle_gap: tr("Mezera v měření"), history_paused_low_space: tr("Záznam pozastaven"),
  history_recording_resumed: tr("Záznam obnoven"), planned_duration_reached: tr("Uplynul plánovaný čas"),
};
const historyAlarmLabels = {
  REFUEL: tr("přiložení"), OVERHEAT: tr("přehřátí"), CHAMBER_SENSOR_FAULT: tr("vnitřní sonda"),
  AMBIENT_SENSOR_FAULT: tr("venkovní sonda"), DEVICE_HEALTH: tr("stav zařízení"),
};
const historyNumber = new Intl.NumberFormat(webLocale.language ?? "cs", {maximumFractionDigits: 1});
const historyDate = new Intl.DateTimeFormat(webLocale.language ?? "cs", {
  timeZone: webLocale.timezone, day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", timeZoneName: "short",
});

function spent(seconds) {
  const whole = Math.max(0, Math.round(seconds));
  const minutes = Math.floor(whole / 60);
  const display = minutes >= 60 ? Math.floor(minutes / 60) + ":" + String(minutes % 60).padStart(2, "0") : minutes;
  return display + ":" + String(whole % 60).padStart(2, "0");
}

function historyLabel(stamp) {
  const elapsed = Number.isFinite(stamp.session_elapsed_s) ? spent(stamp.session_elapsed_s) + tr(" od začátku") : null;
  if (stamp.time_quality !== "unverified") {
    const date = new Date(stamp.utc);
    if (Number.isFinite(date.getTime())) return [elapsed, historyDate.format(date)].filter(Boolean).join(" · ");
  }
  return elapsed ?? tr("Hodiny nejsou nastavené");
}

function historyEventLabel(event) {
  if (event.kind === "intervention") return event.reason === "door" ? tr("Otevření dvířek") : tr("Přiložení");
  const alarm = historyAlarmLabels[event.alarm_kind];
  return (historyEventLabels[event.kind] ?? tr("Provozní událost")) + (alarm ? " · " + alarm : "");
}

/** Skutečná délka měření vylučuje neověřené mezery po restartu. */
function projectHistory(samples) {
  const rows = [];
  const gaps = new Set();
  for (const sample of samples) {
    if (!Number.isFinite(sample.session_elapsed_s)) {
      gaps.add(sample.role);
      continue;
    }
    rows.push({...sample, boot: sample.boot_id ?? "", x: sample.session_elapsed_s, gap: gaps.delete(sample.role)});
  }
  return {rows, missingTime: samples.length !== rows.length};
}

/** Neplatná hodnota, restart či více než 30 s čáru ukončí. */
function historySegments(rows, role) {
  const result = [];
  let current = [];
  for (const row of rows) {
    if (row.role !== role) continue;
    if (row.quality !== "valid" || !Number.isFinite(row.value_c)) {
      if (current.length) result.push(current);
      current = [];
      continue;
    }
    const last = current.at(-1);
    if (last && (row.gap || row.boot !== last.boot || row.x < last.x || row.x - last.x > 30)) {
      result.push(current);
      current = [];
    }
    current.push(row);
  }
  if (current.length) result.push(current);
  return result;
}

function historyStats(rows, role) {
  const values = rows.filter(row => row.role === role && row.quality === "valid" && Number.isFinite(row.value_c))
    .map(row => row.value_c);
  return values.length ? [values.reduce((a, b) => Math.min(a, b)), values.reduce((a, b) => a + b, 0) / values.length, values.reduce((a, b) => Math.max(a, b))] : null;
}

function drawHistory(chart, rows, markers, xmin, xmax) {
  const svg = (tag, attributes, title) => {
    const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    if (title !== undefined) element.textContent = title;
    return element;
  };
  chart.replaceChildren();
  const values = rows.filter(row => row.quality === "valid" && Number.isFinite(row.value_c)).map(row => row.value_c);
  if (!values.length) {
    chart.append(svg("text", {x: 24, y: 55, class: "chart-tick"}, tr("V tomto čase není platná teplota.")));
    return;
  }
  const bottom = Math.floor((values.reduce((a, b) => Math.min(a, b)) - 1) / 5) * 5;
  const top = Math.ceil((values.reduce((a, b) => Math.max(a, b)) + 1) / 5) * 5;
  const x = seconds => 62 + 540 * (seconds - xmin) / Math.max(1, xmax - xmin);
  const end = Math.max(xmin + 1, xmax);
  for (const [seconds, anchor] of [[xmin, "start"], [(xmin + end) / 2, "middle"], [end, "end"]]) {
    chart.append(svg("text", {x: x(seconds), y: 242, "text-anchor": anchor, class: "chart-tick"}, spent(seconds)));
  }
  const y = value => 218 - 194 * (value - bottom) / (top - bottom);
  for (const value of [bottom, (bottom + top) / 2, top]) {
    chart.append(svg("line", {x1: 62, x2: 602, y1: y(value), y2: y(value), class: "chart-grid"}));
    chart.append(svg("text", {x: 4, y: y(value) + 5, class: "chart-tick"}, historyNumber.format(value) + "°"));
  }
  for (const marker of markers) {
    if (marker.x === null) continue;
    const px = x(Math.min(xmax, Math.max(xmin, marker.x)));
    const line = svg("line", {x1: px, x2: px, y1: 24, y2: 218, class: "chart-event"});
    line.append(svg("title", {}, historyEventLabel(marker.event)));
    chart.append(line);
  }
  for (const role of historyRoles) {
    for (const segment of historySegments(rows, role)) {
      if (segment.length === 1) {
        chart.append(svg("circle", {cx: x(segment[0].x), cy: y(segment[0].value_c), r: 3, class: "dot-" + role}));
        continue;
      }
      const buckets = new Map();
      for (const row of segment) {
        const pixel = Math.floor(x(row.x));
        const bucket = buckets.get(pixel) ?? [row, row, row, row];
        if (row.value_c < bucket[1].value_c) bucket[1] = row;
        if (row.value_c > bucket[2].value_c) bucket[2] = row;
        bucket[3] = row;
        buckets.set(pixel, bucket);
      }
      const trace = [...buckets.values()].flatMap(bucket => [...new Set(bucket)].sort((a, b) => a.x - b.x));
      const path = trace.map((row, index) => (index ? "L" : "M") + x(row.x) + " " + y(row.value_c)).join(" ");
      chart.append(svg("path", {d: path, class: "chart-" + role}));
    }
  }
}

// Include start and finish even when the first or last sample is seconds away.
function historyBounds(start, end, markers) {
  let left = start, right = end;
  for (const {x} of markers) {
    if (Number.isFinite(x)) {
      left = Math.min(left, x);
      right = Math.max(right, x);
    }
  }
  return [left, right];
}

function mountHistory() {
  const find = id => document.getElementById("history-" + id);
  const session = find("session");
  if (!session) return;
  const timeline = find("window");
  const from = find("from");
  const to = find("to");
  const reload = find("reload");
  const status = find("state");
  const exportLink = find("export");
  const chart = find("chart");
  const whole = find("whole");
  const recent = find("recent");
  const around = find("refuel");
  const exportJSON = find("export-json");
  let projected = {rows: [], missingTime: false};
  let points = [];
  let events = [];
  let pending;
  let windowTitle;
  let warnings = "";

  function render() {
    const first = points[Number(from.value)];
    const last = points[Number(to.value)];
    const start = first?.x ?? 0;
    const end = last?.x ?? 0;
    find("from-label").textContent = first ? historyLabel(first) : "—";
    find("to-label").textContent = last ? historyLabel(last) : "—";
    const rows = projected.rows.filter(row => row.x >= start && row.x <= end);
    const markers = events.map(event => {
      const x = Number.isFinite(event.session_elapsed_s) ? event.session_elapsed_s : null;
      return {event, x};
    }).filter(marker => marker.x === null ||
      (marker.x >= start || from.value === "0") && (marker.x <= end || to.value === to.max));
    const [left, right] = historyBounds(start, end, markers);
    drawHistory(chart, rows, markers, left, right);
    status.textContent = windowTitle + " · " + tr("Počet vzorků") + " " + rows.length + warnings;
    const stats = find("stats");
    stats.replaceChildren();
    for (const role of historyRoles) {
      const values = historyStats(rows, role);
      const label = document.querySelector(".legend-" + role).textContent;
      const paragraph = document.createElement("p");
      paragraph.textContent = label + (values
        ? " · min " + historyNumber.format(values[0]) + tr(" °C, průměr ") + historyNumber.format(values[1]) +
          " °C, max " + historyNumber.format(values[2]) + " °C"
        : tr(" · žádná platná hodnota"));
      paragraph.textContent = paragraph.textContent.replaceAll(" °C", "\u00a0°C");
      stats.append(paragraph);
    }
    const list = find("events");
    list.replaceChildren();
    const entries = markers.map(marker => historyLabel(marker.event) + " · " + historyEventLabel(marker.event));
    for (const summary of entries.length ? entries : [tr("V této části okna nejsou načtené žádné události.")]) {
      const element = document.createElement("li");
      element.textContent = summary;
      list.append(element);
    }
  }

  function controls(busy) {
    reload.disabled = busy;
    whole.disabled = recent.disabled = busy || !points.length;
    around.disabled = busy || !points.length || !events.some(event => event.kind === "intervention" &&
      event.reason === "refuel" && Number.isFinite(event.session_elapsed_s));
  }

  async function load() {
    pending?.abort();
    const request = new AbortController();
    pending = request;
    const identifier = session.value;
    timeline.hidden = true;
    find("selection").textContent = session.selectedOptions[0].textContent;
    status.textContent = tr("Načítám historii.");
    controls(true);
    try {
      // Read all compact graph pages independently of the event cursor.
      let after = 0, audit = 0, data;
      const rows = [], allEvents = [];
      do {
        const query = new URLSearchParams({samples: String(after !== null), events: String(audit !== null),
          after: String(after ?? 0), event_after: String(audit ?? 0)});
        const timeout = setTimeout(() => request.abort(), 12000);
        try {
          const response = await fetch("/monitor/series/" + encodeURIComponent(identifier) + "?" + query,
            {signal: request.signal, cache: "no-store"});
          if (response.status === 401) throw new Error(tr("Servisní přihlášení vypršelo. Přihlas se v části Servis."));
          if (!response.ok) throw new Error(tr("Historii se nepodařilo načíst."));
          data = await response.json();
        } finally { clearTimeout(timeout); }
        if (pending !== request) return;
        for (const [t, outside, v, boot, utc] of data.values) {
          rows.push({session_elapsed_s: t, role: outside ? "ambient" : "chamber", value_c: v,
            boot_id: data.boots[boot], quality: v === null ? "error" : "valid",
            utc, time_quality: utc ? "trusted" : "unverified"});
        }
        allEvents.push(...(data.events?.items ?? []));
        after = data.after;
        audit = data.events?.next_after ?? null;
        status.textContent = tr("Načítám historii.") + " " + rows.length;
      } while (after !== null || audit !== null);
      {
        projected = projectHistory(rows);
        points = [...new Map(projected.rows.map(row => [row.x, row])).values()];
        document.querySelector(".legend-chamber").textContent = data.profile === "sauna" ? tr("Sonda 1 · plná") : tr("V udírně · plná");
        document.querySelector(".legend-ambient").textContent = data.profile === "sauna" ? tr("Sonda 2 · čárkovaná") : tr("Venku · čárkovaná");
        from.max = to.max = String(Math.max(0, points.length - 1));
        from.value = "0";
        to.value = to.max;
      }
      events = allEvents;
      exportLink.href = "/export/" + encodeURIComponent(identifier) + "/csv";
      exportLink.hidden = false;
      exportJSON.href = "/export/" + encodeURIComponent(identifier) + "/json";
      exportJSON.hidden = false;
      timeline.hidden = false;
      windowTitle = tr("Celá dávka");
      warnings =
        (data.unknown_gap ? tr(" · doba přerušení po restartu není známá") : "") +
        (projected.missingTime ? tr(" · část starších vzorků nemá ověřitelné pořadí v čase dávky") : "");
      render();
    } catch (error) {
      if (pending !== request) return;
      status.textContent = error.name === "AbortError" || error instanceof TypeError
        ? tr("Spojení se přerušilo. Zkus historii načíst znovu.")
        : error.message;
    } finally {
      if (pending === request) controls(false);
    }
  }

  function range(start, end, title) {
    const first = points.findIndex(point => point.x >= start);
    const last = points.findLastIndex(point => point.x <= end);
    if (first < 0 || last < first) return;
    windowTitle = title;
    from.value = String(first);
    to.value = String(last);
    render();
  }

  whole.addEventListener("click", () => range(-Infinity, Infinity, whole.textContent));
  recent.addEventListener("click", () => {
    if (points.length) range(points.at(-1).x - 1800, Infinity, recent.textContent);
  });
  around.addEventListener("click", () => {
    const refuel = events.findLast(event => event.kind === "intervention" && event.reason === "refuel" &&
      Number.isFinite(event.session_elapsed_s));
    if (refuel) range(refuel.session_elapsed_s - 300, refuel.session_elapsed_s + 300, around.textContent);
  });
  let frame;
  function scheduleRender() {
    windowTitle = tr("Vlastní rozsah grafu");
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(render);
  }
  from.addEventListener("input", () => {
    if (Number(from.value) > Number(to.value)) to.value = from.value;
    scheduleRender();
  });
  to.addEventListener("input", () => {
    if (Number(to.value) < Number(from.value)) from.value = to.value;
    scheduleRender();
  });
  session.addEventListener("change", () => {
    exportLink.hidden = exportJSON.hidden = true;
    load();
  });
  reload.addEventListener("click", () => load());
  load();
}

if (typeof document !== "undefined") mountHistory();
if (typeof module !== "undefined") module.exports = {projectHistory, historySegments, historyStats, historyBounds};
