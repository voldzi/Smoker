const webLocale = globalThis.udirnaLocale ?? {};
const tr = (message) => webLocale.messages?.[message] ?? message;

/** Po zápisu ponechá uživatele u dotčeného ovládacího prvku. */
function statusFor(button) {
  const block = button.closest("#session-controls,form") ?? button;
  let status = block === button ? button.nextElementSibling : block.querySelector(".status-message, #session-result");
  if (!status?.matches(".status-message, #session-result")) {
    status = document.createElement("p");
    status.className = "status-message";
    status.setAttribute("role", "status");
    status.tabIndex = -1;
    if (block === button) button.after(status);
    else block.append(status);
  }
  return status;
}

async function submit(path, data, button, onSuccess) {
  const status = statusFor(button);
  button.disabled = true;
  status.classList.remove("error");
  status.textContent = tr("Ukládám…");
  try {
    const response = await fetch(path, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(data),
      credentials: "same-origin",
      signal: AbortSignal.timeout(7000),
    });
    const result = await response.json();
    if (!response.ok) throw Error(typeof result.detail === "string" ? result.detail : tr("Požadavek se nepodařil."));
    status.textContent = onSuccess?.(result) ?? tr("Uloženo na Raspberry Pi.");
    return true;
  } catch (error) {
    status.classList.add("error");
    status.textContent = error instanceof TypeError || ["AbortError", "TimeoutError"].includes(error.name)
      ? tr("Pi neodpovědělo. Výsledek zápisu není jistý. Zkus stejnou akci znovu po obnovení spojení.") : error.message;
    status.focus();
    return false;
  } finally {
    button.disabled = false;
  }
}

const localTime = new Intl.DateTimeFormat(webLocale.language ?? "cs", {
  timeZone: webLocale.timezone, dateStyle: "medium", timeStyle: "short",
});
for (const element of document.querySelectorAll("time")) {
  element.textContent = localTime.format(new Date(element.dateTime));
}
const login = document.querySelector("#login");
login?.addEventListener("submit", (event) => {
  event.preventDefault();
  submit("/login", {password: document.querySelector("#password").value}, login.querySelector("button"), () => {
    window.location.assign("/monitor");
  });
});
const clock = document.querySelector("#sync");
clock?.addEventListener("click", () => submit("/clock", {epoch: Math.floor(Date.now() / 1000)}, clock));
const profile = document.querySelector("#profile");
profile?.addEventListener("submit", (event) => {
  event.preventDefault();
  submit("/profile", {profile: document.querySelector("#profile-value").value}, profile.querySelector("button"),
    () => window.location.assign("/service"));
});

const limits = document.querySelector("#limits");
limits?.addEventListener("submit", (event) => {
  event.preventDefault();
  const command = {revision: Number(limits.dataset.revision), confirmed: true};
  for (const key of ["minimum_c", "target_c", "maximum_c", "horizon_min", "walk_min", "intervention_s"]) {
    command[key] = document.querySelector("#limit-" + key).valueAsNumber;
  }
  for (const key of ["chamber_name", "ambient_name"]) {
    command[key] = document.querySelector("#limit-" + key).value.trim();
  }
  submit("/limits", command, limits.querySelector("button"), (result) => {
    limits.dataset.revision = result.config_revision;
    const probes = document.querySelector("#probe-form");
    if (probes) probes.dataset.revision = result.config_revision;
    return tr("Pracovní meze uloženy.");
  });
});

const probes = document.querySelector("#probe-form");
if (probes) {
  const chamber = document.querySelector("#probe-chamber");
  const ambient = document.querySelector("#probe-ambient");
  let saved = {chamber: chamber.value, ambient: ambient.value};
  const progress = document.querySelector("#probe-progress");
  const identify = document.querySelector("#identify");
  let baseline = null, started = 0, checking = false;
  async function liveProbes(begin = false) {
    if (checking || document.hidden) return;
    checking = true;
    try {
      const response = await fetch("/probes/live", {cache: "no-store", signal: AbortSignal.timeout(3500)});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (!data.editable || data.config_revision !== Number(probes.dataset.revision)) throw Error();
      for (const field of [chamber, ambient]) {
        for (const option of field.options) {
          const value = data.items.find(item => item.sensor_id === option.value);
          option.disabled = value?.quality !== "valid";
          option.textContent = option.value + " · " + (option.disabled ? "—" : value.raw_c.toFixed(1) + " °C");
        }
      }
      const valid = data.items.filter(item => item.quality === "valid" && item.sample_age_s < 15);
      identify.disabled = valid.length !== 2;
      if (begin && valid.length === 2) {
        baseline = new Map(valid.map(item => [item.sensor_id, item.raw_c]));
        started = performance.now();
        progress.textContent = tr("Zahřej v dlani jen první vychladlou sondu.");
      }
      if (baseline && performance.now() - started > 120000) {
        baseline = null;
        progress.textContent = tr("Výsledek není jednoznačný. Opakuj rozpoznání.");
      }
      if (baseline && valid.length === 2 && performance.now() - started >= 10000) {
        const [first, second] = valid.map(item => [item.sensor_id, item.raw_c - baseline.get(item.sensor_id)])
          .sort((a,b) => b[1] - a[1]);
        if (first[1] >= 1.5 && Math.abs(second[1]) <= 0.6) {
          baseline = null;
          chamber.value = first[0];
          ambient.value = second[0];
          progress.textContent = tr("Návrh podle oteplení. Zkontroluj obě role a potvrď je.");
        }
      }
    } catch {
      baseline = null;
      identify.disabled = true;
      progress.textContent = tr("Odečty nejsou aktuální. Obnov stránku.");
    } finally { checking = false; }
  }
  identify.addEventListener("click", () => liveProbes(true));
  setInterval(() => liveProbes(), 5000);
  function keepDistinct(changed, other, previous) {
    if (changed.value === other.value && ![...other.options].find(option => option.value === previous)?.disabled) {
      other.value = previous;
    }
    saved = {chamber: chamber.value, ambient: ambient.value};
  }
  chamber.addEventListener("change", () => keepDistinct(chamber, ambient, saved.chamber));
  ambient.addEventListener("change", () => keepDistinct(ambient, chamber, saved.ambient));
  probes.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!window.confirm(tr("Uložit přiřazení obou sond na Raspberry Pi?"))) return;
    submit("/probes", {
      revision: Number(probes.dataset.revision), chamber_id: chamber.value, ambient_id: ambient.value, confirmed: true,
    }, probes.querySelector("button"), (result) => {
      probes.dataset.revision = result.config_revision;
      if (limits) limits.dataset.revision = result.config_revision;
      chamber.value = result.chamber.sensor_id;
      ambient.value = result.ambient.sensor_id;
      saved = {chamber: chamber.value, ambient: ambient.value};
      document.querySelector("#probe-confirmed").textContent = tr("Role potvrzené na Pi");
      return tr("Pi potvrdilo uložení obou rolí.");
    });
  });
}

const networks = document.querySelector("#networks");
if (networks) {
  const input = document.querySelector("#vpn-cidr");
  function saveNetwork(vpn, button) {
    submit("/networks", {vpn}, button, (result) => {
      input.value = result.vpn ?? "";
      document.querySelector("#vpn-state").textContent = result.vpn ? tr("VPN přístup povolený") : tr("VPN přístup vypnutý");
    });
  }
  networks.addEventListener("submit", (event) => {
    event.preventDefault();
    const vpn = input.value.trim();
    if (!vpn && !window.confirm(tr("Vypnout přístup přes VPN?"))) return;
    saveNetwork(vpn || null, networks.querySelector("button"));
  });
  const stop = document.querySelector("#vpn-stop");
  stop.addEventListener("click", () => {
    if (window.confirm(tr("Vypnout přístup přes VPN?"))) saveNetwork(null, stop);
  });
}

const observe = document.querySelector("#observe");
observe?.addEventListener("click", () => submit("/monitor/view", {enable: observe.dataset.enabled !== "1"},
  observe, () => window.location.assign("/monitor")));
const monitor = document.querySelector("#monitor-snapshot");
if (monitor) {
  const quiet = document.querySelector("#quiet-voltage");
  if (quiet) {
    const key = "udirna.quietVoltage";
    try { quiet.checked = localStorage.getItem(key) === "1"; } catch { /* Session only. */ }
    const render = () => document.documentElement.classList.toggle("quiet-voltage", quiet.checked);
    render();
    document.querySelector("#voltage-setting").hidden = false;
    quiet.addEventListener("change", () => {
      render();
      try { localStorage.setItem(key, quiet.checked ? "1" : "0"); } catch { /* Session only. */ }
    });
  }
  const connection = document.querySelector("#monitor-connection");
  const refreshButton = document.querySelector("#monitor-refresh");
  const reload = document.querySelector("#reload-controls");
  const sessionKey = monitor.firstElementChild.dataset.sessionKey;
  const buttons = [...document.querySelectorAll("[data-session-action]")];
  const pending = new Map();
  const finish = document.querySelector("#finish-dialog");
  let refreshing = false;
  let expired = false;
  let working = false;
  let changed = false;
  let disconnected = false;
  let lastLive = new Date();
  let finishButton;

  function updateButtons() {
    for (const button of buttons) {
      button.disabled = button.dataset.unavailable === "true" || working || disconnected || changed;
    }
    reload.hidden = !changed;
  }

  async function runAction(button) {
    if (working || disconnected || changed) return;
    const action = button.dataset.sessionAction;
    const product = document.querySelector("#batch-product");
    const mass = document.querySelector("#batch-mass");
    const minutes = document.querySelector("#batch-minutes");
    if (action === "start" && product &&
        (!product.reportValidity() || !product.value.trim() || !mass.reportValidity() || !minutes.reportValidity())) {
      if (!product.value.trim()) product.focus();
      return;
    }
    const batch = action === "start" && product ? {
      product: product.value.trim(),
      mass_kg: mass.value ? mass.valueAsNumber : null,
      planned_minutes: minutes.value ? minutes.valueAsNumber : null,
      note: document.querySelector("#batch-note").value.trim() || null,
    } : null;
    const command = {action, session_id: button.dataset.sessionId || null, batch};
    const identity = JSON.stringify(command);
    if (!pending.has(identity)) {
      const entropy = crypto.getRandomValues(new Uint8Array(16));
      pending.set(identity, Array.from(entropy, (value) => value.toString(16).padStart(2, "0")).join(""));
    }
    working = true;
    updateButtons();
    const success = await submit("/session", {...command, request_id: pending.get(identity)}, button, (result) => {
      if (action === "refuel") {
        const stamp = result.last_refuel;
        return stamp?.time_quality && stamp.time_quality !== "unverified"
          ? tr("Přiložení zapsáno · ") + localTime.format(new Date(stamp.utc)) : tr("Přiložení zapsáno.");
      }
      if (action === "enough") return tr("Kontrola zapsána. Výstrahy zůstávají aktivní.");
      if (action === "door") return tr("Otevření dvířek zapsáno.");
      window.location.assign("/monitor");
    });
    if (success) pending.delete(identity);
    working = false;
    updateButtons();
    if (success && ["refuel", "door", "enough"].includes(action)) await refreshMonitor();
  }

  for (const button of buttons) {
    button.addEventListener("click", () => {
      if (button.dataset.sessionAction === "finish") {
        finishButton = button;
        finish.returnValue = "";
        finish.showModal();
      } else {
        runAction(button);
      }
    });
  }
  finish.addEventListener("close", () => {
    if (finish.returnValue === "finish" && finishButton) runAction(finishButton);
  });

  async function refreshMonitor() {
    if (refreshing || expired) return;
    refreshing = true;
    try {
      const response = await fetch("/monitor/snapshot", {cache: "no-store", signal: AbortSignal.timeout(4500)});
      if (response.status === 401) {
        expired = true;
        throw Error(tr("Servisní přihlášení vypršelo."));
      }
      if (!response.ok) throw Error(tr("Přehled není dostupný."));
      monitor.innerHTML = await response.text();
      expireAdvice();
      changed = monitor.firstElementChild.dataset.sessionKey !== sessionKey;
      if (monitor.firstElementChild.dataset.write === "0") {
        document.querySelector("#session-controls").hidden = true;
        reload.href = "/";
        reload.hidden = false;
        changed = true;
      }
      const start = buttons.find(button => button.dataset.sessionAction === "start");
      if (start && !changed) {
        const ready = monitor.firstElementChild.dataset.ready === "1";
        start.dataset.unavailable = String(!ready);
        document.querySelector("#start-reason").hidden = ready;
      }
      lastLive = new Date();
      disconnected = false;
      monitor.classList.remove("disconnected");
      connection.textContent = monitor.firstElementChild.dataset.write === "0" ? "" : changed ? tr("Stav dávky se změnil na jiném zařízení.") : "";
    } catch (error) {
      disconnected = true;
      monitor.classList.add("disconnected");
      const time = localTime.format(lastLive);
      connection.textContent = expired ? tr("Servisní přihlášení vypršelo. Přihlas se znovu přes Obnovit teploty.")
        : tr("Bez spojení s Pi. Poslední známé údaje · ") + time + ".";
    } finally {
      refreshing = false;
      updateButtons();
    }
  }

  const expireAdvice = () => {
    const node = monitor.firstElementChild;
    const valid = Number(node?.dataset.ttl ?? 0);
    setTimeout(() => node?.querySelectorAll("[data-forecast]").forEach(el => { el.hidden = true; }), valid * 1000);
  };
  expireAdvice();
  refreshButton.form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (expired) window.location.assign("/");
    else refreshMonitor();
  });
  setInterval(() => { if (!document.hidden) refreshMonitor(); }, 5000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshMonitor(); });
}

const weatherLocation = document.querySelector("#weather-location");
weatherLocation?.addEventListener("submit", (event) => {
  event.preventDefault();
  submit("/weather/location", {location: {
    name: document.querySelector("#weather-name").value,
    latitude: document.querySelector("#weather-latitude").valueAsNumber,
    longitude: document.querySelector("#weather-longitude").valueAsNumber,
  }}, weatherLocation.querySelector("button"));
});
const stopWeather = document.querySelector("#weather-stop");
stopWeather?.addEventListener("click", () => {
  if (window.confirm(tr("Vypnout sběr počasí?"))) submit("/weather/location", {location: null}, stopWeather);
});

const shutdown = document.querySelector("#shutdown");
shutdown?.addEventListener("click", () => {
  if (window.confirm(tr("Opravdu vypnout krabičku? Potom ji budeš muset zapnout ručně."))) {
    submit("/shutdown", {boot: shutdown.dataset.boot, confirm: true}, shutdown, () => {
      shutdown.hidden = true;
      return tr("Příkaz přijat. Než odpojíš napájení, ověř vypnutí přímo na Pi.");
    });
  }
});
const wifi = document.querySelector("#wifi");
if (wifi) {
  const confirm = wifi.querySelector("#wifi-confirm");
  const cancel = wifi.querySelector("#wifi-cancel");
  const scan = wifi.querySelector("#wifi-scan");
  const test = wifi.querySelector("button[type=submit]");
  const key = "wifi-trial";
  function display(reply) {
    const current = wifi.querySelector("#wifi-current");
    current.textContent = reply.available ? [reply.ssid, reply.signal != null ? reply.signal + " dBm" : ""].join(" ")
      : tr("Správa Wi-Fi vyžaduje místní službu na Pi.");
    const list = wifi.querySelector("#ssids");
    list.replaceChildren(...reply.networks.map(name => new Option(name, name)));
    test.hidden = !reply.available || reply.pending;
    confirm.hidden = !reply.pending || !sessionStorage.getItem(key);
    cancel.hidden = confirm.hidden;
    if (!reply.pending) sessionStorage.removeItem(key);
    return reply.pending ? tr("Ověř nové spojení nebo počkej na automatický návrat.") : "";
  }
  function status() { return submit("/wifi", {action: "status"}, scan, display); }
  scan.addEventListener("click", async () => {
    if (await submit("/wifi", {action: "scan"}, scan)) setTimeout(status, 2500);
  });
  wifi.addEventListener("submit", event => {
    event.preventDefault();
    if (test.hidden || !window.confirm(tr("Vyzkoušet novou síť"))) return;
    const field = wifi.querySelector("#wifi-key");
    const payload = {action: "try", ssid: wifi.querySelector("#ssid").value,
      password: field.value, attempt: crypto.randomUUID()};
    field.value = "";
    sessionStorage.setItem(key, payload.attempt);
    submit("/wifi", payload, test, display);
  });
  cancel.addEventListener("click", () => submit("/wifi",
    {action: "cancel", attempt: sessionStorage.getItem(key)}, cancel, () => {
      cancel.hidden = confirm.hidden = true;
      return tr("Ověř připojení v původní síti.");
    }));
  confirm.addEventListener("click", () => submit("/wifi",
    {action: "confirm", attempt: sessionStorage.getItem(key)}, confirm, display));
  status();
}
