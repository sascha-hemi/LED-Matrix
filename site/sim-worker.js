// Web Worker des Simulators: lädt Pyodide, entpackt den Quelltext von Pixelwand und rendert Frames.
// Hier läuft derselbe Python-Code wie auf dem Raspberry Pi (pixelwand.browser.BrowserSimulator).
let sim = null;
let paused = false;
let timer = null;
let frameMs = 0;
let lastStatus = 0;
let nextFrame = 0;
const FRAME_INTERVAL = 1000 / 30;
const STATUS_INTERVAL = 500;

// Von einem Python-Traceback bleibt für die Seite nur die letzte Zeile mit der eigentlichen Meldung
const reason = (error) => String((error && error.message) || error).trim().split("\n").pop();
const progress = (text) => postMessage({ type: "progress", text });

function callSim(method, args) {
  const answer = JSON.parse(sim.call(method, JSON.stringify(args || {})));
  if (!answer.ok) throw new Error(answer.error);
  return answer.value;
}

function loop() {
  timer = null;
  if (paused || !sim) return;
  const started = performance.now();
  try {
    const proxy = sim.tick();
    const pixels = new Uint8Array(proxy.toJs());
    proxy.destroy();
    frameMs += (performance.now() - started - frameMs) * 0.1;
    postMessage({ type: "frame", pixels: pixels.buffer, width: sim.width, height: sim.height, brightness: sim.brightness }, [pixels.buffer]);
    if (started - lastStatus > STATUS_INTERVAL) {
      lastStatus = started;
      postMessage({ type: "status", status: callSim("status"), frameMs });
    }
  } catch (error) {
    postMessage({ type: "fatal", error: reason(error) });
    return;
  }
  // Fester Takt statt fester Pause: so gleicht der nächste Frame die Ungenauigkeit von setTimeout aus
  nextFrame = Math.max(nextFrame + FRAME_INTERVAL, performance.now() - FRAME_INTERVAL);
  timer = setTimeout(loop, Math.max(0, nextFrame - performance.now()));
}

async function init({ pyodideUrl, bundleUrl, packages, columns, rows }) {
  progress("Python-Laufzeit wird geladen");
  importScripts(pyodideUrl + "pyodide.js");
  const pyodide = await loadPyodide({ indexURL: pyodideUrl });
  progress("Pakete werden geladen (NumPy, Pillow, Pydantic)");
  await pyodide.loadPackage(packages);
  progress("Pixelwand wird geladen");
  const response = await fetch(bundleUrl);
  if (!response.ok) throw new Error(`Quelltext-Paket nicht gefunden (HTTP ${response.status})`);
  pyodide.unpackArchive(await response.arrayBuffer(), "zip", { extractDir: "/sim" });
  progress("Renderer startet");
  pyodide.globals.set("sim_columns", columns);
  pyodide.globals.set("sim_rows", rows);
  sim = pyodide.runPython(`
import sys
from pathlib import Path
sys.path.insert(0, "/sim/lib")
from pixelwand.browser import BrowserSimulator
BrowserSimulator(Path("/sim/config"), [Path("/sim/store/plugins")], Path("/sim/var"), sim_columns, sim_rows)
`);
  postMessage({ type: "ready", info: callSim("info") });
  loop();
}

onmessage = (event) => {
  const message = event.data;
  if (message.type === "init") {
    init(message).catch((error) => postMessage({ type: "fatal", error: reason(error) }));
  } else if (message.type === "call") {
    try {
      postMessage({ type: "result", id: message.id, value: callSim(message.method, message.args) });
    } catch (error) {
      postMessage({ type: "result", id: message.id, error: reason(error) });
    }
  } else if (message.type === "pause") {
    paused = message.value;
    if (!paused && timer === null && sim) loop();
  }
};
