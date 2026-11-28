// Projektseite: lädt die Seitendaten und den Plugin-Index (dieselbe Datei, die auch das Display liest).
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

const CATEGORY_LABELS = { animation: "Animationen", ambient: "Stimmung", clock: "Uhren", winter: "Winter", icons: "Icons", widget: "Widgets", dashboard: "Dashboards", weather: "Wetter", game: "Spiele" };
const label = (category) => CATEGORY_LABELS[category] || category;

function permissionLines(plugin) {
  const permissions = plugin.permissions || {};
  const ha = permissions.homeassistant || {};
  const lines = [];
  if ((ha.read || []).length) lines.push("Liest diese Home-Assistant-Entities: " + ha.read.join(", "));
  if ((ha.call_services || []).length) lines.push("Ruft Home-Assistant-Dienste auf: " + ha.call_services.join(", "));
  if ((permissions.network || []).length) lines.push("Greift auf diese Adressen zu: " + permissions.network.join(", "));
  if (permissions.storage === "plugin") lines.push("Speichert eigene Daten auf dem Gerät");
  return lines;
}

function formatSize(bytes) {
  return bytes < 1024 ? `${bytes} Byte` : `${(bytes / 1024).toFixed(bytes < 10240 ? 1 : 0)} KB`;
}

let plugins = [];
let activeCategory = "";

function showDetail(plugin) {
  const version = plugin.versions[plugin.versions.length - 1];
  const command = `pixelwand plugin install ${plugin.id}`;
  const copy = el("button", { class: "button", type: "button" }, "Kopieren");
  copy.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(command); copy.textContent = "Kopiert"; }
    catch { copy.textContent = "Nicht möglich"; }
    setTimeout(() => { copy.textContent = "Kopieren"; }, 1800);
  });
  const lines = permissionLines(plugin);
  const permission = plugin.has_code
    ? el("div", { class: "permission code" },
        el("strong", {}, "Enthält Programmcode. "),
        lines.length ? "Verlangt folgende Berechtigungen:" : "Verlangt keine besonderen Berechtigungen.",
        lines.length ? el("ul", {}, ...lines.map((line) => el("li", {}, line))) : null)
    : el("div", { class: "permission" }, el("strong", {}, "Nur Inhalte. "), "Dieses Plugin enthält keinen Programmcode und wird ohne Rückfrage installiert.");
  const components = plugin.components.map((component) =>
    el("li", {}, component.name ? el("code", {}, component.name) : "Inhalte", component.description ? ` – ${component.description}` : ""));
  const usage = plugin.components.find((component) => component.type === "scene" && component.name);
  $("detailBody").replaceChildren(
    plugin.preview ? el("img", { src: plugin.preview, alt: `Vorschau von ${plugin.name}` }) : null,
    el("div", { class: "content" },
      el("div", {}, el("h2", { id: "detailTitle" }, plugin.name), el("p", { class: "sub" }, `${plugin.id} · Version ${version.version}`)),
      el("p", {}, plugin.description),
      permission,
      el("div", {}, el("h3", {}, "Installieren"),
        el("p", { class: "note", style: "margin-top:6px" }, "In der Weboberfläche des Displays unter „Store“ oder auf der Kommandozeile:"),
        el("div", { class: "install", style: "margin-top:10px" }, el("pre", {}, el("code", {}, command)), copy)),
      usage ? el("div", {}, el("h3", {}, "Verwenden"),
        el("pre", {}, el("code", {}, `scenes:\n  meine_szene: { type: ${usage.name} }`))) : null,
      el("div", {}, el("h3", {}, "Enthält"), el("ul", { style: "margin-top:8px" }, ...components)),
      el("dl", {},
        el("dt", {}, "Kategorien"), el("dd", {}, plugin.categories.map(label).join(", ") || "–"),
        el("dt", {}, "Mindestgröße"), el("dd", {}, plugin.min_canvas[0] > 1 ? `${plugin.min_canvas[0]} × ${plugin.min_canvas[1]} Pixel` : "beliebig"),
        el("dt", {}, "Lizenz"), el("dd", {}, plugin.license || "nicht angegeben"),
        el("dt", {}, "Paketgröße"), el("dd", {}, formatSize(version.size)),
        el("dt", {}, "SHA-256"), el("dd", {}, el("code", {}, version.sha256))),
      el("div", { class: "links" },
        el("a", { class: "button", href: version.url }, "Paket herunterladen"),
        usage ? el("a", { class: "button", href: `simulator.html?scene=${encodeURIComponent(usage.name)}` }, "Im Simulator ansehen") : null,
        plugin.homepage ? el("a", { class: "button", href: plugin.homepage }, "Quellcode") : null)));
  $("detail").showModal();
}

function renderCards() {
  const query = $("search").value.trim().toLowerCase();
  const visible = plugins.filter((plugin) =>
    (!activeCategory || plugin.categories.includes(activeCategory)) &&
    (!query || [plugin.name, plugin.id, plugin.description, ...plugin.categories.map(label)].some((text) => text.toLowerCase().includes(query))));
  $("cards").replaceChildren(...visible.map((plugin) => {
    const version = plugin.versions[plugin.versions.length - 1].version;
    return el("button", { class: "card", type: "button", "aria-label": `${plugin.name}: Details anzeigen`, onclick: () => showDetail(plugin) },
      plugin.preview ? el("img", { src: plugin.preview, alt: "", loading: "lazy" }) : null,
      el("div", { class: "body" },
        el("div", { class: "title" }, el("h3", {}, plugin.name), el("span", { class: "version" }, version)),
        el("p", {}, plugin.description),
        el("div", { class: "tags" },
          el("span", { class: "tag " + (plugin.has_code ? "code" : "content") }, plugin.has_code ? "Code" : "Inhalte"),
          ...plugin.categories.map((category) => el("span", { class: "tag" }, label(category))))));
  }));
  $("storeEmpty").hidden = visible.length > 0 || plugins.length === 0;
}

function renderChips() {
  const categories = [...new Set(plugins.flatMap((plugin) => plugin.categories))].sort((a, b) => label(a).localeCompare(label(b), "de"));
  const chip = (value, text) => el("button", { class: "chip", type: "button", "aria-pressed": String(activeCategory === value),
    onclick: () => { activeCategory = value; renderChips(); renderCards(); } }, text);
  $("chips").replaceChildren(chip("", "Alle"), ...categories.map((category) => chip(category, label(category))));
}

function renderSite(site) {
  $("gallery").replaceChildren(...site.gallery.map((item) =>
    el("figure", {}, el("a", { class: "frame", href: `simulator.html?scene=${encodeURIComponent(item.type)}`, title: `${item.title} im Simulator öffnen` },
        el("img", { src: item.preview, alt: `Vorschau der Szene ${item.title}`, loading: "lazy" })),
      el("figcaption", {}, el("span", {}, item.title), el("code", {}, item.type)))));
  const names = (kind) => site.core[kind].map((component) => component.name.replace("core.", "")).join(", ");
  $("coreList").textContent = `Außerdem dabei – Widgets für Dashboards: ${names("widget")}. Übergänge: ${names("transition")}.`;
  $("built").textContent = `Seite erzeugt am ${new Date(site.built).toLocaleDateString("de-DE")} aus dem Stand des Repositorys.`;

  const indexUrl = `${site.base_url}plugins/index.json`;
  const status = $("storeStatus");
  if (site.signed) {
    status.className = "status ok";
    status.textContent = "Index ist signiert";
    $("sourceHint").textContent = "Trage die Quelle in config/pixelwand.yaml ein. Das Display prüft die Signatur des Index und den Hash jedes Pakets.";
    $("sourceSnippet").textContent = `plugins:\n  sources:\n    - name: official\n      url: ${indexUrl}\n      key: ${site.public_key}`;
  } else {
    status.className = "status warn";
    status.textContent = "Index ist noch nicht signiert";
    $("sourceHint").textContent = "Der Index ist noch nicht signiert, deshalb nimmt das Display ihn als Quelle nicht an. Bis dahin installierst du Plugins aus dem geklonten Repository:";
    $("sourceSnippet").textContent = "plugins:\n  sources:\n    - { name: lokal, path: store/plugins }";
  }
}

async function load() {
  try {
    const [site, index] = await Promise.all([
      fetch("data/site.json").then((response) => response.json()),
      fetch("plugins/index.json").then((response) => response.json()),
    ]);
    plugins = index.plugins;
    renderSite(site);
    renderChips();
    renderCards();
  } catch (error) {
    $("storeStatus").className = "status warn";
    $("storeStatus").textContent = "Plugin-Index konnte nicht geladen werden";
    console.error(error);
  }
}

$("search").addEventListener("input", renderCards);
$("detail").addEventListener("click", (event) => { if (event.target === $("detail")) $("detail").close(); });
load();
