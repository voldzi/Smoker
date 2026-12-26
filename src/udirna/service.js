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
  for (const key of ["minimum_c", "target_c", "maximum_c", "horizon_min", "intervention_s"]) {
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

const monitor = document.querySelector("#monitor-snapshot");
if (monitor) {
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
      if (action === "door") return tr("Otevření dvířek zapsáno.");
      window.location.assign("/monitor");
    });
    if (success) pending.delete(identity);
    working = false;
    updateButtons();
    if (success && ["refuel", "door"].includes(action)) await refreshMonitor();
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
      changed = monitor.firstElementChild.dataset.sessionKey !== sessionKey;
      const start = buttons.find(button => button.dataset.sessionAction === "start");
      if (start && !changed) {
        const ready = monitor.firstElementChild.dataset.ready === "1";
        start.dataset.unavailable = String(!ready);
        document.querySelector("#start-reason").hidden = ready;
      }
      lastLive = new Date();
      disconnected = false;
      monitor.classList.remove("disconnected");
      connection.textContent = changed ? tr("Stav dávky se změnil na jiném zařízení.") : "";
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
