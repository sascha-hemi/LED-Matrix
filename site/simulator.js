// Simulator-Seite: Bedienelemente und LED-Darstellung. Gerendert wird im Web Worker (sim-worker.js).
const $ = (id) => document.getElementById(id);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
}

// Werte der Beispielkonfiguration, die sich im Simulator verstellen lassen
const STATE_CONTROLS = [
  { entity: "sensor.wohnzimmer_temperatur", label: "Wohnzimmer", unit: "°C", min: 10, max: 30, step: 0.1 },
  { entity: "sensor.aussen_temperatur", label: "Außen", unit: "°C", min: -15, max: 35, step: 0.5 },
  { entity: "sensor.pv_power", label: "Solar", unit: "W", min: 0, max: 6000, step: 50 },
  { entity: "sensor.grid_power", label: "Netz", unit: "W", min: -4000, max: 4000, step: 50 },
  { entity: "sensor.battery_power", label: "Batterie", unit: "W", min: -3000, max: 3000, step: 50 },
  { entity: "sensor.battery_level", label: "Akkustand", unit: "%", min: 0, max: 100, step: 1 },
];
const WEATHER = { sunny: "Sonnig", partlycloudy: "Teils bewölkt", cloudy: "Bewölkt", rainy: "Regen", snowy: "Schnee", "lightning-rainy": "Gewitter", fog: "Nebel", "clear-night": "Klare Nacht" };
const SOURCES = { playlist: "Playlist", pinned: "angeheftet", interrupt: "Unterbrechung", fallback: "Ersatz" };
const AUTO = "";

let worker = null;
let info = null;
let status = null;
let callId = 0;
const pending = new Map();
let frames = 0;
let fps = 0;

// --- Darstellung -------------------------------------------------------------------

const screen = $("screen");
const context = screen.getContext("2d");
const small = document.createElement("canvas");
const smallContext = small.getContext("2d");
let image = null;
let mask = null;
let cell = 4;
let lastFrame = null;

function resizeScreen(width, height) {
  const target = screen.parentElement.clientWidth * Math.min(window.devicePixelRatio || 1, 2);
  cell = Math.max(2, Math.min(10, Math.round(target / width)));
  if (small.width !== width || small.height !== height) {
    small.width = width;
    small.height = height;
    image = smallContext.createImageData(width, height);
    for (let i = 3; i < image.data.length; i += 4) image.data[i] = 255;
  }
  if (screen.width !== width * cell || screen.height !== height * cell) {
    screen.width = width * cell;
    screen.height = height * cell;
    mask = null;
  }
}

function ledMask() {
  // Dunkle Fläche mit einem runden Loch je LED; wird über das vergrößerte Bild gelegt
  const tile = document.createElement("canvas");
  tile.width = tile.height = cell;
  const tileContext = tile.getContext("2d");
  tileContext.fillStyle = "#050608";
  tileContext.fillRect(0, 0, cell, cell);
  tileContext.globalCompositeOperation = "destination-out";
  tileContext.beginPath();
  tileContext.arc(cell / 2, cell / 2, cell * 0.43, 0, Math.PI * 2);
  tileContext.fill();
  const result = document.createElement("canvas");
  result.width = screen.width;
  result.height = screen.height;
  const resultContext = result.getContext("2d");
  resultContext.fillStyle = resultContext.createPattern(tile, "repeat");
  resultContext.fillRect(0, 0, result.width, result.height);
  return result;
}

function draw(frame) {
  lastFrame = frame;
  resizeScreen(frame.width, frame.height);
  const source = new Uint8Array(frame.pixels);
  const target = image.data;
  // Ein Monitor ist viel dunkler als ein LED-Panel: die Helligkeit wird deshalb nur abgeschwächt dargestellt
  const gain = frame.brightness <= 0 ? 0 : Math.pow(frame.brightness, 0.45);
  for (let i = 0, j = 0; i < source.length; i += 3, j += 4) {
    target[j] = source[i] * gain;
    target[j + 1] = source[i + 1] * gain;
    target[j + 2] = source[i + 2] * gain;
  }
  smallContext.putImageData(image, 0, 0);
  context.globalCompositeOperation = "source-over";
  context.globalAlpha = 1;
  context.imageSmoothingEnabled = false;
  context.drawImage(small, 0, 0, screen.width, screen.height);
  if ($("ledLook").checked && cell >= 3) {
    context.imageSmoothingEnabled = true;
    context.globalCompositeOperation = "lighter";
    context.globalAlpha = 0.3;
    context.drawImage(small, 0, 0, screen.width, screen.height);
    context.globalCompositeOperation = "source-over";
    context.globalAlpha = 1;
    if (!mask) mask = ledMask();
    context.drawImage(mask, 0, 0);
  }
  frames += 1;
}

// --- Verbindung zum Worker ------------------------------------------------------------

function call(method, args = {}) {
  return new Promise((resolve, reject) => {
    callId += 1;
    pending.set(callId, { resolve, reject });
    worker.postMessage({ type: "call", id: callId, method, args });
  });
}

function say(text, kind = "") {
  $("message").textContent = text;
  $("message").className = "sim-message " + kind;
}

async function run(method, args, target = say) {
  try {
    const value = await call(method, args);
    target("");
    return value;
  } catch (error) {
    target(error.message, "error");
    return undefined;
  }
}

function fail(text) {
  $("overlay").hidden = false;
  $("overlay").classList.add("failed");
  $("overlayText").textContent = "Der Simulator konnte nicht starten: " + text;
  $("overlayNote").textContent = "Er braucht einen aktuellen Browser mit WebAssembly und eine Internetverbindung.";
  $("controls").inert = true;
}

// --- Bedienelemente -------------------------------------------------------------------

function sceneTitle(key) {
  const scene = info.scenes.find((item) => item.key === key);
  return scene ? scene.title : key.startsWith("__notify") ? "Nachricht" : key;
}

function renderScenes() {
  const pinned = status && status.pinned;
  $("scenes").replaceChildren(...info.scenes.map((scene) =>
    el("button", { class: "chip" + (scene.plugin ? " plugin" : ""), type: "button", "aria-pressed": String(pinned === scene.key),
      disabled: !scene.fits, title: scene.fits ? (scene.plugin ? "Aus dem Plugin-Store" : null) : `Braucht mindestens ${scene.min_canvas[0]} × ${scene.min_canvas[1]} Pixel`,
      onclick: () => showScene(scene.key) }, scene.title)));
}

async function showScene(key) {
  await run("show", { scene: key });
  $("editScene").value = key;
  loadEditor();
}

function renderStatus() {
  if (!status) return;
  $("stScene").textContent = status.scene ? sceneTitle(status.scene) : "–";
  const source = SOURCES[status.source] || status.source || "–";
  $("stSource").textContent = status.source === "playlist" && status.playlist
    ? `Playlist ${status.playlist}${status.manual_playlist ? "" : " (Zeitplan)"}` : source;
  $("stCanvas").textContent = `${status.canvas[0]} × ${status.canvas[1]} Pixel`;
  const limit = status.power_limit_enabled ? ` von ${Math.round(status.power_limit_watts)} W` : "";
  $("stPower").textContent = `${status.power_watts.toFixed(0)} W${limit}${status.power_limited ? " · begrenzt" : ""}`;
  $("stPower").className = status.power_limited ? "limited" : "";
  $("stBrightness").textContent = `${Math.round(status.effective_brightness)} %`;
  $("stRender").textContent = `${status.frameMs.toFixed(1)} ms · ${fps} Bilder/s`;
  for (const chip of $("scenes").children) {
    const scene = info.scenes.find((item) => item.title === chip.textContent);
    chip.setAttribute("aria-pressed", String(Boolean(scene) && status.pinned === scene.key));
  }
  if (status.last_error && status.last_error !== renderStatus.shown) {
    renderStatus.shown = status.last_error;
    say("Fehler in einer Szene: " + status.last_error, "error");
  }
}

function renderStates() {
  const rows = STATE_CONTROLS.filter((control) => info.states[control.entity]).map((control) => {
    const value = Number(info.states[control.entity].state);
    const output = el("output", {}, `${value} ${control.unit}`);
    const input = el("input", { type: "range", min: control.min, max: control.max, step: control.step, value });
    input.addEventListener("input", () => {
      output.textContent = `${Number(input.value)} ${control.unit}`;
      run("set_state", { entity: control.entity, state: Number(input.value) });
    });
    return el("label", { class: "field range" }, el("span", {}, control.label + " ", output), input);
  });
  const weather = info.states["weather.home"];
  if (weather) {
    const select = el("select", {}, ...Object.entries(WEATHER).map(([value, text]) =>
      el("option", { value, selected: value === weather.state }, text)));
    select.addEventListener("change", () => run("set_state", { entity: "weather.home", state: select.value }));
    rows.unshift(el("label", { class: "field" }, el("span", {}, "Wetter"), select));
  }
  $("states").replaceChildren(...rows);
}

function renderDisplay() {
  const options = (count, selected) => Array.from({ length: count }, (_, index) =>
    el("option", { value: index + 1, selected: index + 1 === selected }, String(index + 1)));
  $("columns").replaceChildren(...options(info.limits.columns, info.columns));
  $("rows").replaceChildren(...options(info.limits.rows, info.rows));
  const current = info.status;
  $("brightness").value = current.brightness;
  $("brightnessOut").textContent = `${current.brightness} %`;
  $("limit").max = info.panels * 40;
  $("limit").value = Math.round(current.power_limit_watts);
  $("limitOut").textContent = `${Math.round(current.power_limit_watts)} W`;
  $("limitOn").checked = current.power_limit_enabled;
  $("identify").checked = current.identify;
}

function renderAll() {
  status = { ...info.status, frameMs: status ? status.frameMs : 0 };
  const selected = $("editScene").value;
  $("playlist").replaceChildren(
    ...info.playlists.map((name) => el("option", { value: name }, name)),
    el("option", { value: AUTO }, "Nach Zeitplan"));
  $("playlist").value = info.status.manual_playlist || AUTO;
  $("notifyIcon").replaceChildren(el("option", { value: "" }, "ohne"),
    ...info.icons.map((name) => el("option", { value: name, selected: name === "washing" }, name)));
  $("editScene").replaceChildren(...info.scenes.map((scene) => el("option", { value: scene.key }, `${scene.title} (${scene.key})`)));
  if (selected) $("editScene").value = selected;
  renderScenes();
  renderStates();
  renderDisplay();
  renderStatus();
}

async function loadEditor() {
  const source = await run("scene_source", { scene: $("editScene").value }, editorSay);
  if (source !== undefined) {
    $("editor").value = source;
    loadEditor.original = source;
  }
}

function editorSay(text, kind = "") {
  $("editorMessage").textContent = text;
  $("editorMessage").className = "sim-message " + kind;
}

async function changeLayout() {
  const next = await run("set_layout", { columns: Number($("columns").value), rows: Number($("rows").value) });
  if (next) {
    info = next;
    renderAll();
  } else {
    renderDisplay();
  }
}

function bind() {
  $("playlist").addEventListener("change", () => run("playlist", { name: $("playlist").value || null }));
  $("next").addEventListener("click", () => run("next"));
  $("notifyForm").addEventListener("submit", (event) => {
    event.preventDefault();
    run("notify", { text: $("notifyText").value, icon: $("notifyIcon").value || null, color: $("notifyColor").value });
  });
  $("doorbell").addEventListener("click", async () => {
    await run("set_state", { entity: "binary_sensor.tuerklingel", state: "on" });
    setTimeout(() => run("set_state", { entity: "binary_sensor.tuerklingel", state: "off" }), 1000);
  });
  $("columns").addEventListener("change", changeLayout);
  $("rows").addEventListener("change", changeLayout);
  $("brightness").addEventListener("input", () => {
    $("brightnessOut").textContent = `${$("brightness").value} %`;
    run("set_brightness", { percent: Number($("brightness").value) });
  });
  const limit = () => {
    $("limitOut").textContent = `${$("limit").value} W`;
    $("limit").disabled = !$("limitOn").checked;
    run("set_power_limit", { enabled: $("limitOn").checked, watts: Number($("limit").value) });
  };
  $("limit").addEventListener("input", limit);
  $("limitOn").addEventListener("change", limit);
  $("identify").addEventListener("change", () => run("set_identify", { on: $("identify").checked }));
  $("ledLook").addEventListener("change", () => { if (lastFrame) draw(lastFrame); });
  $("editScene").addEventListener("change", loadEditor);
  $("reset").addEventListener("click", () => { $("editor").value = loadEditor.original || ""; editorSay(""); });
  $("apply").addEventListener("click", async () => {
    const scene = $("editScene").value;
    try {
      await call("update_scene", { scene, source: $("editor").value });
      await call("show", { scene });
      editorSay("Übernommen. Die Szene ist jetzt angeheftet.", "ok");
    } catch (error) {
      editorSay(error.message, "error");
    }
  });
  document.addEventListener("visibilitychange", () => worker && worker.postMessage({ type: "pause", value: document.hidden }));
  window.addEventListener("resize", () => { if (lastFrame) draw(lastFrame); });
  setInterval(() => { fps = frames; frames = 0; }, 1000);
}

async function ready(first) {
  info = first;
  $("overlay").hidden = true;
  $("controls").inert = false;
  renderAll();
  const wanted = new URLSearchParams(location.search).get("scene");
  const match = wanted && info.scenes.find((scene) => scene.fits && (scene.key === wanted || scene.type === wanted));
  if (match) await showScene(match.key);
  else { $("editScene").value = info.status.scene && info.scenes.some((s) => s.key === info.status.scene) ? info.status.scene : info.scenes[0].key; loadEditor(); }
}

async function start() {
  bind();
  let settings;
  try {
    settings = (await fetch("data/site.json").then((response) => response.json())).simulator;
  } catch (error) {
    fail("Die Seitendaten fehlen.");
    return;
  }
  $("downloadSize").textContent = settings.download_mb;
  worker = new Worker("sim-worker.js");
  worker.onerror = (event) => fail(event.message || "Fehler im Worker");
  worker.onmessage = (event) => {
    const message = event.data;
    if (message.type === "frame") draw(message);
    else if (message.type === "status") { status = { ...message.status, frameMs: message.frameMs }; renderStatus(); }
    else if (message.type === "progress") $("overlayText").textContent = message.text;
    else if (message.type === "ready") ready(message.info);
    else if (message.type === "fatal") fail(message.error);
    else if (message.type === "result") {
      const waiting = pending.get(message.id);
      pending.delete(message.id);
      if (!waiting) return;
      if (message.error !== undefined) waiting.reject(new Error(message.error));
      else waiting.resolve(message.value);
    }
  };
  worker.postMessage({
    type: "init",
    pyodideUrl: settings.pyodide_url,
    bundleUrl: new URL(settings.bundle, location.href).href,
    packages: settings.packages,
    columns: 3,
    rows: 2,
  });
}

start();
