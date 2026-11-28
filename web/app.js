// Doel Exchange status page. No build step on purpose: this deploys without
// Node, so the pipeline works before the real frontend exists.
//
// Every string goes through t() against i18n/en.json — per the README plan,
// keys are in place from day one and only English is populated for now.

const DEFAULT_COUNTRY = "DE";
const COUNTRIES = ["DE", "IN"];

let strings = {};

function t(key, params = {}) {
  const raw = strings[key];
  if (raw === undefined) return key;
  return raw.replace(/\{(\w+)\}/g, (_, name) =>
    params[name] === undefined ? `{${name}}` : params[name]
  );
}

const el = (id) => document.getElementById(id);

function setText(id, value) {
  const node = el(id);
  if (node) node.textContent = value;
}

async function getJSON(path) {
  const res = await fetch(path, { headers: { accept: "application/json" } });
  if (!res.ok) throw Object.assign(new Error(path), { status: res.status });
  return res.json();
}

async function loadStrings() {
  try {
    strings = await getJSON("i18n/en.json");
  } catch {
    strings = {};
  }
}

function applyStaticStrings() {
  document.title = t("app.name");
  setText("app-name", t("app.name"));
  setText("app-tagline", t("app.tagline"));
  setText("taxonomy-heading", t("taxonomy.heading"));
  setText("endpoint-heading", t("endpoint.heading"));
  setText("region-label", t("region.label"));
  setText("footer-note", t("footer.contract_frozen"));
}

async function renderHealth() {
  const badge = el("health-badge");
  try {
    const health = await getJSON("/v1/health");
    const mode = health.mock_mode ? t("status.mock_mode") : t("status.live_mode");
    badge.textContent = `${t("status.api_online")} · ${mode}`;
    badge.className = "badge badge-ok";
  } catch {
    badge.textContent = t("status.api_offline");
    badge.className = "badge badge-err";
  }
}

// Money arrives as integer minor units + ISO code. Formatting happens here,
// in the display layer, never on the server.
function formatMinor(amountMinor, currency, locale) {
  return new Intl.NumberFormat(locale, { style: "currency", currency }).format(
    amountMinor / 100
  );
}

async function renderRegion(country) {
  const box = el("region-body");
  try {
    const region = await getJSON(`/v1/regions/${country}`);
    const radiusKm = Math.round(region.match_radius_m / 1000);
    const rows = [
      [t("region.currency"), `${region.currency} · ${formatMinor(123456, region.currency, region.default_locale)}`],
      [t("region.standards"), region.standards_provider],
      [t("region.radius"), `${radiusKm} km`],
      [t("region.languages"), region.languages.join(", ")],
    ];
    box.innerHTML = rows
      .map(
        ([k, v]) =>
          `<div class="row"><span class="k">${k}</span><span class="v">${v}</span></div>`
      )
      .join("");
  } catch (err) {
    box.innerHTML = `<p class="err">${country}: ${err.status || "error"}</p>`;
  }
}

async function renderTaxonomy(country) {
  const box = el("taxonomy-body");
  try {
    const tax = await getJSON(`/v1/taxonomy?country=${country}`);
    if (!tax.categories.length) {
      box.innerHTML = `<p class="muted">${t("taxonomy.none")}</p>`;
      return;
    }
    box.innerHTML = tax.categories
      .map((cat) => {
        const attrs = cat.attributes.map((a) => a.key).join(", ") || "—";
        return `<div class="card">
            <div class="card-title">${t(cat.label_key)}</div>
            <div class="card-meta">${t("taxonomy.unit")}: ${cat.unit}</div>
            <div class="card-meta">${t("taxonomy.attributes")}: ${attrs}</div>
          </div>`;
      })
      .join("");
  } catch (err) {
    box.innerHTML = `<p class="err">${err.status || "error"}</p>`;
  }
}

// Probes each contract endpoint so the page doubles as an integration
// dashboard: 501 means routed-but-unimplemented, which is expected early on.
const ENDPOINTS = [
  ["GET", "/v1/health"],
  ["GET", "/v1/regions/DE"],
  ["GET", "/v1/taxonomy?country=DE"],
  ["GET", "/v1/changes"],
  ["GET", "/v1/requirements/00000000-0000-0000-0000-000000000000/matches"],
];

async function renderEndpoints() {
  const box = el("endpoint-body");
  const results = await Promise.all(
    ENDPOINTS.map(async ([method, path]) => {
      try {
        const res = await fetch(path);
        return [method, path, res.status];
      } catch {
        return [method, path, 0];
      }
    })
  );

  box.innerHTML = results
    .map(([method, path, status]) => {
      let cls = "badge-err";
      let label = String(status || "unreachable");
      if (status === 200) {
        cls = "badge-ok";
        label = `200 ${t("endpoint.ok")}`;
      } else if (status === 501) {
        cls = "badge-wip";
        label = `501 ${t("endpoint.not_implemented")}`;
      }
      return `<div class="row">
          <span class="k"><code>${method} ${path}</code></span>
          <span class="badge ${cls}">${label}</span>
        </div>`;
    })
    .join("");
}

function buildCountryPicker() {
  const select = el("country-select");
  select.innerHTML = COUNTRIES.map(
    (c) => `<option value="${c}">${c}</option>`
  ).join("");
  select.value = DEFAULT_COUNTRY;
  select.addEventListener("change", () => {
    renderRegion(select.value);
    renderTaxonomy(select.value);
  });
}

async function main() {
  await loadStrings();
  applyStaticStrings();
  buildCountryPicker();
  renderHealth();
  renderEndpoints();
  renderRegion(DEFAULT_COUNTRY);
  renderTaxonomy(DEFAULT_COUNTRY);
}

main();
