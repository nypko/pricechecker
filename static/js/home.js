// The home page (spec §5.1, templates/index.html). The server renders every phone's row for the default settings and
// embeds a summary per phone (versions with a price, lowest total, China saving, memory and storage sizes) and what the
// spec search needs (k: processor families, operating systems, screen band); this module filters, sorts and searches
// those, and re-renders the rows with blocks.js from the region's home files when the visitor's settings differ from the
// defaults or a memory or storage size is picked. No markup of its own beyond blocks.js output.
// The pure helpers are exported for tests/js/home_cases.mjs; everything touching the page is guarded.
import { rows as viewRows, bestOf, gap } from "./view.js";
import * as B from "./blocks.js";
import { load, isDefault, watched } from "./settings.js";

const FIRST = 20;
const memOf = (st) => { const m = /^(\d+)\/(\d+)$/.exec(st || ""); return m ? [+m[1], +m[2]] : null; };
const romOf = (st) => (memOf(st) || [])[1] || null, ramOf = (st) => (memOf(st) || [])[0] || null;
const round2 = (v) => Math.round(v * 100) / 100;

/** Rows sold with the storage size `rom` and the memory `ram` (GB; 0 or "" for any). */
export const narrow = (rows, rom, ram = 0) => (rom || ram
  ? rows.filter((r) => (!rom || romOf(r.storage) === +rom) && (!ram || ramOf(r.storage) === +ram)) : rows);

/** What the chips, sorts and the memory and storage lists need from a phone's rows (pricechecker/site/pages/home.py
 *  summary(): the same keys, only those that apply): china / global = 1 when that version has a current price, cheap =
 *  lowest current total, gap = the settled China saving, roms / rams = every storage and memory size the phone is sold
 *  with (not narrowed); none = 1 when a size was asked for and the phone isn't sold in it (say 16 GB with 256 GB). */
export function summarize(rows, rom = 0, ram = 0) {
  const n = narrow(rows, rom, ram), out = {};
  if (bestOf(n, "china")) out.china = 1;
  if (bestOf(n, "global")) out.global = 1;
  const ok = n.filter((r) => r.state === "ok");
  if (ok.length) out.cheap = round2(Math.min(...ok.map((r) => r.total)));
  const g = gap(n);
  if (g) out.gap = round2(g.diff);
  const roms = [...new Set(rows.map((r) => romOf(r.storage)).filter(Boolean))].sort((a, b) => a - b);
  if (roms.length) out.roms = roms;
  const rams = [...new Set(rows.map((r) => ramOf(r.storage)).filter(Boolean))].sort((a, b) => a - b);
  if (rams.length) out.rams = rams;
  if ((rom || ram) && !n.length) out.none = 1;
  return out;
}

/** Offers from home files -> Map(phone id -> view rows) for the settings. */
export function groupRows(offers, tax, s) {
  const by = new Map();
  for (const o of offers) { if (!by.has(o.id)) by.set(o.id, []); by.get(o.id).push(o); }
  return new Map([...by].map(([id, list]) => [id, viewRows(list, tax, s)]));
}

const tokens = (str) => String(str || "").toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);

/** Search: every word of the query is a whole word of the brand, name or other name (`aka`: a version sold under
 *  another name), in any order; the last word, once it is 3+ letters, may be the start of one (so typing "x9 ult"
 *  already finds the Ultra, but "x9" doesn't find the X90). */
export function matches(p, q) {
  const w = tokens(q);
  if (!w.length) return true;
  const hay = tokens(`${p.brand} ${p.name} ${p.aka || ""}`);
  return w.every((x, i) => hay.some((t) => t === x || (i === w.length - 1 && x.length >= 3 && t.startsWith(x))));
}

/** The spec search's fields: does phone p have value v? (k: the server's specs_of; s: the summary) */
const SPEC = {
  cpu: (p, v) => ((p.k || {}).cpu || []).includes(v),
  ram: (p, v) => ((p.s || {}).rams || []).includes(+v),
  storage: (p, v) => ((p.s || {}).roms || []).includes(+v),
  os: (p, v) => ((p.k || {}).os || []).includes(v),
  scr: (p, v) => (p.k || {}).scr === v,
};

/** The ids that stay on the list, in the order given. phones: {id, name, brand, announced, drop?, s: summary, k: specs}.
 *  chip: all | both | china | global | drop | watched; brand: lower case or ""; storage, ram: GB or ""; cpu, os, scr:
 *  a spec search value or ""; watched: Set of ids. */
export function filterRows(phones, { chip = "all", brand = "", q = "", watched: w = new Set(), ...spec } = {}) {
  const on = Object.entries(spec).filter(([k, v]) => v && SPEC[k]);
  return phones.filter((p) => {
    const s = p.s || {};
    if (brand && String(p.brand).toLowerCase() !== brand) return false;
    if (chip === "both" && !(s.china && s.global)) return false;
    if (chip === "china" && !s.china) return false;
    if (chip === "global" && !s.global) return false;
    if (chip === "drop" && !p.drop) return false;
    if (chip === "watched" && !w.has(p.id)) return false;
    if (s.none) return false;
    if (!on.every(([k, v]) => SPEC[k](p, v))) return false;
    return matches(p, q);
  }).map((p) => p.id);
}

/** How many phones each choice of one spec field would leave, the other filters as they are: {value: phones}. Counted on
 *  the sizes each phone is sold with, so a memory and a storage size that don't come together still count. */
export function specCounts(phones, opts, field, values) {
  const loose = phones.map((p) => (p.s && p.s.none ? { ...p, s: { ...p.s, none: 0 } } : p));
  return Object.fromEntries(values.map((v) => [v, filterRows(loose, { ...opts, [field]: v }).length]));
}

/** All ids in the sort's order. new: announced, newest first; save: the biggest settled China saving first, phones
 *  without one last; cheap: the lowest current total (any version) first, unpriced last; drop: phones with a listing
 *  drop this week first, the biggest drop first. The rest keep newest-first order. */
export function sortRows(phones, sort) {
  const base = phones.map((p, i) => [p, i]).sort(([a, i], [b, j]) => String(b.announced || "").localeCompare(String(a.announced || "")) || i - j).map(([p]) => p);
  const key = { save: (p) => (p.s || {}).gap, cheap: (p) => (p.s || {}).cheap, drop: (p) => p.drop || undefined }[sort];
  if (!key) return base.map((p) => p.id);
  const has = base.filter((p) => key(p) !== undefined && key(p) !== null), rest = base.filter((p) => !has.includes(p));
  const dir = sort === "cheap" ? 1 : -1;
  has.sort((a, b) => dir * (key(a) - key(b)));   // stable: ties keep newest-first order
  return [...has, ...rest].map((p) => p.id);
}

/** The marks a phone's row carries: "↓ this week" for phones with a listing drop, "Watched" for ids in `w`. */
export const marksOf = (p, w = new Set()) => [...(p.drop ? [{ kind: "drop", text: "↓ this week" }] : []), ...(w.has(p.id) ? [{ kind: "watch", text: "Watched" }] : [])];

/** The phones' rows as HTML: one home_row block each, carrying its marks (they are part of the block).
 *  phone: {id, name, announced, drop?, l?: the China version's label, rows}; w: Set of watched ids. */
export function listHtml(phones, s, root = "", w = new Set()) {
  return phones.map((p) => B.homeRow(p, p.rows || [], s, { china: p.l || "China", global: "Global" }, root, marksOf(p, w))).join("");
}

/** The empty list's message and button: filters when no search text is typed, else the search. */
export function emptyState(q) {
  const t = String(q || "").trim();
  return t ? { text: `No phones match “${t}”. Try fewer words.`, button: "Clear search", clear: "search" }
    : { text: "No phones match these filters.", button: "Clear filters", clear: "filters" };
}

const getJson = (u) => fetch(u).then((r) => { if (!r.ok) throw new Error(u); return r.json(); });
const json = (v, d) => { try { return v ? JSON.parse(v) : d; } catch (e) { return d; } };

function wire(root) {
  const $ = (id) => document.getElementById(id);
  const files = json(root.dataset.files, {}), list = $("list"), q = $("hq");
  const phones = json($("home-meta").textContent, []);
  const stock = new Map(phones.map((p) => [p.id, p.s || {}]));   // the server's default-settings summaries
  const dflt = new Map([...list.children].map((li) => [li.dataset.id, li]));   // and its rows
  let els = dflt, seq = 0, note = "";

  // ---- past the first rows the page has plain links (li.lite); the full rows come from the home-rows files ----
  const rest = json(root.dataset.rest, []);
  let restP = null;
  const loadRest = () => restP || (restP = Promise.all(rest.map(getJson)).then((docs) => {
    const tpl = document.createElement("template");
    tpl.innerHTML = docs.map((d) => d.html).join("");
    tpl.content.querySelectorAll("li[data-id]").forEach((li) => dflt.set(li.dataset.id, li));
  }).catch((e) => { restP = null; throw e; }));
  const lite = (ids) => els === dflt && ids.some((id) => dflt.get(id)?.classList.contains("lite"));
  const S = { chip: "all", brand: "", sort: "new", rom: "", ram: "", cpu: "", os: "", scr: "", q: "", all: false };
  const ss = $("specsearch"), fields = [...ss.querySelectorAll("select[data-k]")];
  const opts = () => ({ chip: S.chip, brand: S.brand, storage: S.rom, ram: S.ram, cpu: S.cpu, os: S.os, scr: S.scr, q: S.q, watched: watched() });
  const FIELD = { rom: "storage" };   // the select's data-k -> its filterRows option

  // ---- the region's home parts (all of them, in parallel) and the tax file; a failed load is forgotten so the next try fetches again ----
  const docs = new Map();
  const loadRegion = (region) => {
    if (!docs.has(region)) {
      docs.set(region, Promise.all([Promise.all((files[region] || []).map(getJson)), getJson(root.dataset.tax)])
        .then(([parts, tax]) => ({ offers: parts.flatMap((d) => d.offers), tax }))
        .catch((e) => { docs.delete(region); throw e; }));
    }
    return docs.get(region);
  };

  // ---- paint ----
  function paintChips() {
    const n = watched().size;
    const wc = root.querySelector('#chips [data-f="watched"]');
    if (wc) { wc.hidden = !n; wc.querySelector(".n").textContent = n; }
    if (S.chip === "watched" && !n) S.chip = "all";
    root.querySelectorAll("#chips button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.b ? S.brand === b.dataset.b : S.chip === b.dataset.f && (b.dataset.f !== "all" || !S.brand)));
    });
    $("sort").value = S.sort;
  }
  // each choice says how many phones it would leave; one that would leave none can't be picked (unless it is picked)
  function paintSpecs() {
    const chosen = [];
    for (const sel of fields) {
      const k = sel.dataset.k, f = FIELD[k] || k, o = opts();
      const vals = [...sel.options].filter((x) => x.value).map((x) => x.value);
      const n = specCounts(phones, o, f, vals);
      for (const x of sel.options) {
        if (!x.value) continue;
        x.textContent = `${x.dataset.l} (${n[x.value]})`;
        x.disabled = !n[x.value] && sel.value !== x.value;
      }
      if (sel.value) chosen.push(sel.selectedOptions[0].dataset.l + (k === "ram" ? " RAM" : ""));
    }
    const on = $("ss-on");
    on.hidden = !chosen.length;
    on.textContent = chosen.join(", ");
    $("ss-clear").hidden = !chosen.length;
  }
  function render() {
    paintChips();
    paintSpecs();
    const order = sortRows(phones, S.sort);
    const keep = new Set(filterRows(phones, opts()));
    const ids = order.filter((id) => keep.has(id));
    const vis = S.all || S.q ? ids : ids.slice(0, FIRST);
    // a plain-link row asked for (Show all, a search, a sort): draw again once the full rows are in; offline, the
    // links stay, which still lead to every phone
    if (lite(vis)) loadRest().then(render, () => {});
    list.removeAttribute("data-cap");
    const w = watched();
    list.replaceChildren(...vis.map((id) => els.get(id)).filter(Boolean));
    list.querySelectorAll("li[data-id]").forEach((li) => {   // the Watched mark follows this device's list
      const on = li.querySelector(".mark.watch"), want = w.has(li.dataset.id);
      if (want && !on) {
        let m = li.querySelector(".marks");
        if (!m) { m = document.createElement("span"); m.className = "marks"; li.append(m); }
        m.insertAdjacentHTML("beforeend", '<span class="mark watch">Watched</span>');
      } else if (!want && on) { const m = on.parentElement; on.remove(); if (!m.children.length) m.remove(); }
    });
    $("count").textContent = note || (ids.length ? `${ids.length} ${ids.length === 1 ? "phone" : "phones"} · lowest delivered price per version` : "");
    const sa = $("showall");
    sa.hidden = vis.length >= ids.length;
    sa.textContent = `Show all ${ids.length} phones`;
    const nr = $("no-results");
    nr.hidden = ids.length > 0;
    const es = emptyState(S.q);
    $("nr-text").textContent = es.text;
    const nb = $("nr-clear");
    nb.textContent = es.button; nb.dataset.clear = es.clear;
    list.hidden = !ids.length;
  }

  // ---- settings or storage changed: the default rows and summaries, or re-priced from the region's files ----
  function apply() {
    const s = load(), token = ++seq;
    if (isDefault(s) && !S.rom && !S.ram) {
      els = dflt; phones.forEach((p) => { p.s = stock.get(p.id); }); note = ""; render();
      return Promise.resolve();
    }
    return loadRegion(s.region).then(({ offers, tax }) => {
      if (token !== seq) return;   // a newer change came in while the files loaded
      const by = groupRows(offers, tax, s), rom = S.rom, ram = S.ram;
      const view = phones.map((p) => ({ ...p, rows: narrow(by.get(p.id) || [], rom, ram) }));
      els = new Map();
      const tpl = document.createElement("template");
      tpl.innerHTML = listHtml(view, s, "", watched());
      tpl.content.querySelectorAll("li[data-id]").forEach((li) => els.set(li.dataset.id, li));
      phones.forEach((p) => { p.s = summarize(by.get(p.id) || [], rom, ram); });
      note = ""; render();
    }, () => {
      if (token !== seq) return;
      // offline or a missing file: the prices on screen stay; say so only when the visitor asked for something new
      if (S.rom || S.ram) {
        S.rom = S.ram = ""; $("rom").value = $("ram").value = "";
        note = "Couldn't load prices for that memory or storage size. Try again."; render();
      }
    }).catch((e) => console.error(e));   // a bug while painting: say so in the console
  }

  // ---- controls ----
  const setQ = (v) => {
    S.q = v;
    if (v.trim()) { S.chip = "all"; S.brand = ""; }   // typing searches every phone: a chip chosen before would hide the match without saying why
    render();
  };
  q.addEventListener("input", () => setQ(q.value));
  $("nr-clear").addEventListener("click", (e) => {
    if (e.currentTarget.dataset.clear === "search") { q.value = ""; setQ(""); q.focus(); return; }
    S.chip = "all"; S.brand = ""; S.all = false;
    clearSpecs();
  });
  // the spec search: memory and storage re-price the rows (apply), the other fields only filter
  function clearSpecs() {
    const sized = S.rom || S.ram;
    for (const sel of fields) { sel.value = ""; S[sel.id] = ""; }
    if (sized) apply(); else render();
  }
  for (const sel of fields) {
    sel.addEventListener("change", () => { S[sel.id] = sel.value; if (sel.id === "rom" || sel.id === "ram") apply(); else render(); });
  }
  $("ss-clear").addEventListener("click", clearSpecs);
  $("sort").addEventListener("change", (e) => { S.sort = e.target.value; render(); });
  // folded to one line on a phone, open on a wide screen
  if (window.matchMedia && matchMedia("(min-width: 720px)").matches) ss.open = true;
  root.addEventListener("click", (ev) => {
    const t = ev.target, chip = t.closest("#chips button");
    if (chip) {
      if (chip.dataset.b) S.brand = S.brand === chip.dataset.b ? "" : chip.dataset.b;
      else { S.chip = chip.dataset.f; if (S.chip === "all") S.brand = ""; }
      render();
    } else if (t.closest("#showall")) { S.all = true; render(); }
  });
  for (const id of ["rom", "ram"]) {   // warm up before the choice is made
    $(id).addEventListener("focus", () => { loadRegion(load().region).catch(() => {}); }, { once: true });
  }

  window.addEventListener("dp:settings", () => apply());
  window.addEventListener("storage", (e) => {
    if (!e.key || e.key === "pc-watch") render();
    if (!e.key || (e.key.startsWith("pc-") && e.key !== "pc-watch")) apply();
  });
  window.addEventListener("pageshow", (e) => { if (e.persisted) render(); });   // back from a phone page after watching it

  // ---- the header's search form: filtering is live, so Enter must not reload the page ----
  q.form.addEventListener("submit", (e) => { e.preventDefault(); q.blur(); });

  // ---- "?q=<text>" fills and applies the search, "#search" focuses it ----
  const params = new URLSearchParams(location.search), qp = params.get("q") || "";
  if (qp) { q.value = qp; setQ(qp); } else render();
  if (qp || params.has("q") || location.hash === "#search") q.focus({ preventScroll: !!qp });
  if (!isDefault(load())) apply();
  // the rest of the rows once the page is idle (a few KB gzipped), so Show all, a search or a sort draws at once
  const idle = window.requestIdleCallback || ((f) => setTimeout(f, 1500));
  if (rest.length) idle(() => { loadRest().catch(() => {}); });
}

if (typeof document !== "undefined") {
  const start = () => { const root = document.getElementById("home"); if (root) wire(root); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
}
