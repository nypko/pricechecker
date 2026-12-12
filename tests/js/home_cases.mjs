// static/js/home.js: filter and sort, region and storage cases. node home_cases.mjs exits non-zero on the first failed case.
// node home_cases.mjs --summaries <home files, comma separated> <tax file>: prints {id: summary} for EU/card/EUR (parity check).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { filterRows, sortRows, summarize, groupRows, narrow, matches, listHtml, emptyState, specCounts } from "../../static/js/home.js";
import { DEFAULT } from "../../static/js/view.js";

if (process.argv[2] === "--summaries") {
  const offers = process.argv[3].split(",").flatMap((f) => JSON.parse(readFileSync(f, "utf8")).offers);
  const tax = JSON.parse(readFileSync(process.argv[4], "utf8"));
  const out = {};
  for (const [id, rows] of groupRows(offers, tax, DEFAULT)) out[id] = summarize(rows);
  console.log(JSON.stringify(out));
  process.exit(0);
}

const TAX = { EU: { rate_pct: 21, countries: {} }, UK: { rate_pct: 20 }, US: { rate_pct: 0 }, CA: { rate_pct: 13, provinces: {} }, AU: { rate_pct: 10 }, Global: { rate_pct: 0 } };
const money = (eur) => ({ eur, gbp: eur * 0.86, usd: eur * 1.16, cad: eur * 1.6, aud: eur * 1.75 });
const zero = money(0);
const offer = (id, edition, storage, eur, extra = {}) => ({
  id, edition, storage, money: money(eur), pay: { card: 0, paypal: 3.5, bank: 0 }, ship: { EU: zero, UK: zero, US: zero }, duties: { EU: true, UK: true, US: true },
  available: true, store_label: "Shop", ...extra });
const s = DEFAULT;

// ---- fixtures: Oppo X9 Ultra / X9 Pro / X90 Ultra, a Pixel sold by one store, a 1 TB phone ----
const meta = [
  { id: "oppo-find-x9-ultra", name: "Oppo Find X9 Ultra", brand: "Oppo", announced: "2026-10-10" },
  { id: "oppo-find-x9-pro", name: "Oppo Find X9 Pro", brand: "Oppo", announced: "2026-10-12" },
  { id: "oppo-find-x90-ultra", name: "Oppo Find X90 Ultra", brand: "Oppo", announced: "2026-04-01" },
  { id: "pixel-11", name: "Google Pixel 11", brand: "Google", announced: "2026-08-20" },
  { id: "galaxy-s27", name: "Samsung Galaxy S27 Ultra", brand: "Samsung", announced: "2026-07-01" },
  { id: "no-date", name: "Old Phone", brand: "Honor", announced: "" },
];
const offers = [
  offer("oppo-find-x9-ultra", "china", "16/512", 900), offer("oppo-find-x9-ultra", "global", "16/512", 1100),
  offer("oppo-find-x9-ultra", "china", "16/1024", 1000), offer("oppo-find-x9-ultra", "global", "16/1024", 1300),
  offer("oppo-find-x9-pro", "china", "12/256", 700),
  offer("oppo-find-x90-ultra", "global", "12/256", 600),
  offer("pixel-11", "global", "12/256", 800, { store_label: "Gomibo" }),
  offer("galaxy-s27", "global", "12/512", 1500), offer("galaxy-s27", "china", "12/512", 1450),
];
const by = groupRows(offers, TAX, s);
const phones = meta.map((m) => ({ ...m, s: summarize(by.get(m.id) || []) }));
const ids = (opts) => filterRows(phones, { chip: "all", brand: "", storage: "", q: "", watched: new Set(), ...opts });

// search: whole words, any order; the last word may be a prefix of 3+ letters; brand counts
assert.deepEqual(ids({ q: "x9 ultra", brand: "oppo" }), ["oppo-find-x9-ultra"]);
assert.deepEqual(ids({ q: "ultra x9", brand: "oppo" }), ["oppo-find-x9-ultra"]);
assert.deepEqual(ids({ q: "Ultra X9" }), ["oppo-find-x9-ultra"]);
assert.deepEqual(ids({ q: "x9 ult" }), ["oppo-find-x9-ultra"]);
assert.deepEqual(ids({ q: "x9" }), ["oppo-find-x9-ultra", "oppo-find-x9-pro"]);
assert.deepEqual(ids({ q: "google" }), ["pixel-11"]);
assert.deepEqual(ids({ q: "no such phone" }), []);
assert.ok(matches(phones[0], "  find   x9 "));
assert.ok(!matches(phones[0], "x"), "a lone letter is a whole word only");
// a version sold under another name (catalog `sold_as`, row meta `aka`) is found by that name too
const k100 = { id: "redmi-k100-pro-max", name: "Redmi K100 Pro Max", brand: "Redmi", aka: "POCO F9 Ultra" };
assert.ok(matches(k100, "poco f9 ultra") && matches(k100, "f9 ult") && matches(k100, "k100"));
assert.ok(!matches({ ...k100, aka: undefined }, "poco"));

// chips
assert.deepEqual(ids({ chip: "both" }), ["oppo-find-x9-ultra", "galaxy-s27"]);
assert.deepEqual(ids({ chip: "china" }), ["oppo-find-x9-ultra", "oppo-find-x9-pro", "galaxy-s27"]);
assert.deepEqual(ids({ chip: "global" }), ["oppo-find-x9-ultra", "oppo-find-x90-ultra", "pixel-11", "galaxy-s27"]);
assert.deepEqual(ids({ chip: "watched", watched: new Set(["no-date", "pixel-11"]) }), ["pixel-11", "no-date"], "watched keeps the list's order");
assert.deepEqual(ids({ brand: "samsung" }), ["galaxy-s27"]);

// storage: only phones sold with that storage stay (an empty rows phone has none)
assert.deepEqual(ids({ storage: "1024" }), ["oppo-find-x9-ultra"]);
assert.deepEqual(ids({ storage: "256" }), ["oppo-find-x9-pro", "oppo-find-x90-ultra", "pixel-11"]);
assert.deepEqual(ids({ storage: "512" }), ["oppo-find-x9-ultra", "galaxy-s27"]);
// ... and prices become each phone's cheapest at that storage
const one = narrow(by.get("oppo-find-x9-ultra"), 1024);
assert.deepEqual([...new Set(one.map((r) => r.storage))], ["16/1024"]);
assert.equal(summarize(by.get("oppo-find-x9-ultra"), 1024).cheap, one.find((r) => r.state === "ok").total);
assert.deepEqual(summarize(by.get("oppo-find-x9-ultra"), 1024).roms, [512, 1024], "the memories it is sold with don't shrink");

// sorts
const order = (sort, list = phones) => sortRows(list, sort);
assert.deepEqual(order("new"), ["oppo-find-x9-pro", "oppo-find-x9-ultra", "pixel-11", "galaxy-s27", "oppo-find-x90-ultra", "no-date"]);
// cheapest settled gap first (a bigger China saving), phones without a gap last in newest order
assert.ok(summarize(by.get("oppo-find-x9-ultra")).gap > summarize(by.get("galaxy-s27")).gap);
assert.deepEqual(order("save"), ["oppo-find-x9-ultra", "galaxy-s27", "oppo-find-x9-pro", "pixel-11", "oppo-find-x90-ultra", "no-date"]);
// lowest best ok total (any version), phones with no price last
assert.deepEqual(order("cheap"), ["oppo-find-x90-ultra", "oppo-find-x9-pro", "pixel-11", "oppo-find-x9-ultra", "galaxy-s27", "no-date"]);
// phones with a listing drop first, the biggest drop first; the rest keep newest order
const withDrops = phones.map((p) => ({ ...p, drop: { "pixel-11": 60, "galaxy-s27": 120 }[p.id] || 0 }));
assert.deepEqual(order("drop", withDrops), ["galaxy-s27", "pixel-11", "oppo-find-x9-pro", "oppo-find-x9-ultra", "oppo-find-x90-ultra", "no-date"]);

// a store that doesn't deliver to the region: the Global cell reads "–" (its Gomibo-only Pixel)
const us = { region: "US", area: "", pay: "card", cur: "usd" };
const pix = groupRows([offer("pixel-11", "global", "12/256", 800, { ship: { EU: zero, US: false }, store_label: "Gomibo" })], TAX, us).get("pixel-11");
const html = listHtml([{ ...meta[3], rows: pix }], us, "");
assert.match(html, /<span class="p none gl"><span class="lab">Global<\/span><b>–<\/b><\/span>/);
assert.match(html, /<span class="p none cn"><span class="lab">China<\/span><b>–<\/b><\/span>/);
const eu = listHtml([{ ...meta[3], rows: by.get("pixel-11") }], s, "");
assert.match(eu, /<span class="p gl"><span class="lab">Global<\/span><b class="num">€/);
assert.match(eu, /<span class="p none cn"><span class="lab">China<\/span><b>–<\/b>/);
// the Asia label for brands that use it
assert.match(listHtml([{ ...meta[0], l: "Asia", rows: by.get("oppo-find-x9-ultra") }], s, ""), /<span class="p cn"><span class="lab">Asia<\/span>/);
assert.match(listHtml([{ ...meta[0], rows: [] }], s, "../"), /href="\.\.\/phones\/oppo-find-x9-ultra"/);
// no price at all: both cells read "–" (the row stays; the server writes the same)
assert.match(listHtml([{ ...meta[5], rows: [] }], s, ""), /<span class="p none cn"><span class="lab">China<\/span><b>–<\/b><\/span><span class="p none gl"><span class="lab">Global<\/span><b>–<\/b><\/span>/);

// marks, inside the row's li after its link: "↓ this week" from the phone's drop (kept when rows are rebuilt), "Watched" for watched ids
const mk = (id, drop) => listHtml([{ ...meta.find((m) => m.id === id), drop, rows: by.get(id) || [] }], s, "", new Set(["pixel-11"]));
const dropped = mk("galaxy-s27", 120), plain = mk("oppo-find-x9-pro", 0), watchedRow = mk("pixel-11", 0);
assert.match(dropped, /<\/a><span class="marks"><span class="mark drop">↓ this week<\/span><\/span><\/li>$/);
assert.doesNotMatch(dropped, /mark watch/);
assert.doesNotMatch(plain, /marks|class="mark /);
assert.match(watchedRow, /<\/a><span class="marks"><span class="mark watch">Watched<\/span><\/span><\/li>$/);
assert.match(mk("pixel-11", 30), /mark drop">↓ this week<\/span><span class="mark watch">Watched/);
assert.equal((dropped.match(/<li /g) || []).length, 1, "one li per phone, no wrapper");
// empty list: filters wording without search text, search wording with it
assert.deepEqual(emptyState(""), { text: "No phones match these filters.", button: "Clear filters", clear: "filters" });
assert.deepEqual(emptyState("   "), { text: "No phones match these filters.", button: "Clear filters", clear: "filters" });
assert.deepEqual(emptyState(" x99 "), { text: "No phones match “x99”. Try fewer words.", button: "Clear search", clear: "search" });
// memory: like storage, only phones sold with it stay, and the prices become each phone's cheapest at that size
assert.deepEqual(ids({ ram: "16" }), ["oppo-find-x9-ultra"]);
assert.deepEqual(summarize(by.get("galaxy-s27")).rams, [12]);
assert.deepEqual([...new Set(narrow(by.get("oppo-find-x9-ultra"), 0, 16).map((r) => r.storage))], ["16/512", "16/1024"]);
assert.deepEqual([...new Set(narrow(by.get("oppo-find-x9-ultra"), 1024, 16).map((r) => r.storage))], ["16/1024"]);
assert.equal(narrow(by.get("oppo-find-x9-ultra"), 256, 16).length, 0);
// a memory and a storage size that the phone isn't sold in together: none = 1, and the phone leaves the list
assert.equal(summarize(by.get("oppo-find-x9-ultra"), 256, 16).none, 1);
assert.equal(summarize(by.get("oppo-find-x9-ultra"), 512, 16).none, undefined);
assert.equal(summarize(by.get("oppo-find-x9-ultra")).none, undefined, "no size asked for: never none");
const sized = phones.map((p) => ({ ...p, s: summarize(by.get(p.id) || [], 256, 12) }));
assert.deepEqual(filterRows(sized, { storage: "256", ram: "12" }), ["oppo-find-x9-pro", "oppo-find-x90-ultra", "pixel-11"]);

// processor, operating system and screen: from the server's k (pages/home.py specs_of); a phone with two chip families is in both
const K = { "oppo-find-x9-ultra": { cpu: ["snapdragon"], os: ["android"], scr: "l" }, "oppo-find-x9-pro": { cpu: ["dimensity"], os: ["android"], scr: "m" },
  "oppo-find-x90-ultra": { cpu: ["snapdragon"], os: ["android"], scr: "fold" }, "pixel-11": { cpu: ["tensor"], os: ["android"], scr: "s" },
  "galaxy-s27": { cpu: ["snapdragon", "exynos"], os: ["android"], scr: "l" }, "no-date": { os: ["android"] } };
const speced = phones.map((p) => ({ ...p, k: K[p.id], drop: p.id === "pixel-11" ? 40 : 0 }));
const pick = (o) => filterRows(speced, o);
assert.deepEqual(pick({ cpu: "snapdragon" }), ["oppo-find-x9-ultra", "oppo-find-x90-ultra", "galaxy-s27"]);
assert.deepEqual(pick({ cpu: "exynos" }), ["galaxy-s27"]);
assert.deepEqual(pick({ cpu: "snapdragon", scr: "l" }), ["oppo-find-x9-ultra", "galaxy-s27"]);
assert.deepEqual(pick({ cpu: "snapdragon", scr: "l", chip: "china" }), ["oppo-find-x9-ultra", "galaxy-s27"]);
assert.deepEqual(pick({ cpu: "snapdragon", scr: "l", storage: "1024" }), ["oppo-find-x9-ultra"]);
assert.deepEqual(pick({ os: "ios" }), []);
assert.deepEqual(pick({ scr: "fold" }), ["oppo-find-x90-ultra"]);
assert.deepEqual(pick({ cpu: "kirin" }), [], "a phone without a known chip matches no processor");
assert.deepEqual(pick({ chip: "drop" }), ["pixel-11"], "the drop chip: phones with a drop this week");
assert.deepEqual(pick({ cpu: "", os: "", scr: "", ram: "", storage: "" }).length, 6, "empty fields filter nothing");
// counts: what each choice would leave, the other filters as they are
assert.deepEqual(specCounts(speced, {}, "cpu", ["snapdragon", "dimensity", "tensor", "exynos"]), { snapdragon: 3, dimensity: 1, tensor: 1, exynos: 1 });
assert.deepEqual(specCounts(speced, { scr: "l" }, "cpu", ["snapdragon", "tensor"]), { snapdragon: 2, tensor: 0 });
assert.deepEqual(specCounts(speced, { chip: "global", cpu: "snapdragon" }, "scr", ["s", "m", "l", "fold"]), { s: 0, m: 0, l: 2, fold: 1 });
assert.deepEqual(specCounts(sized.map((p) => ({ ...p, k: K[p.id] })), { storage: "256", ram: "12" }, "ram", ["12", "16"]), { 12: 3, 16: 0 },
  "a size the list is narrowed to doesn't hide the phones another size would bring");

// "sold as": the other name shows on the row, under its version's label
assert.match(listHtml([{ ...meta[0], sa: { global: "Oppo Find X9 Ultra Global" }, rows: by.get("oppo-find-x9-ultra") }], s, ""),
  /<span class="aka">Global version sold as <b>Oppo Find X9 Ultra Global<\/b><\/span>/);
// a one-version phone: one wide cell, and the meta line says which version
const solo = listHtml([{ ...meta[1], eds: ["china"], rows: by.get("oppo-find-x9-pro") }], s, "");
assert.match(solo, /<span class="two one"><span class="p cn">/);
assert.match(solo, /<span class="meta">1 store · China only<\/span>/);
assert.doesNotMatch(solo, /Global/);
assert.match(listHtml([{ ...meta[5], rows: [] }], s, ""), /<span class="meta">No current price<\/span>/);
console.log("home cases: ok");
