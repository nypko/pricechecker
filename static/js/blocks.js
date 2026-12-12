// The D blocks: every price on the site is shown through one of these. Each is the twin of a Jinja macro in
// templates/_d/blocks.html (same name in snake_case, same root element, class and text); the text helpers mirror
// pricechecker/site/blocks.py. tests/test_blocks.py keeps the two sides equal. Pure: each returns an HTML string; page
// modules insert it and wire the buttons (data-e, data-m). Rows come from view.js; s = {region, area, pay, cur};
// labels = the brand's edition names {global, china}. No DOM, no I/O, no dynamic import().
import { bestOf, gap, nearestMemory } from "./view.js";
import { PAY_BY, PLACE } from "./settings.js";
import { verdict as carrierVerdict, countryFor, COUNTRY_NAMES } from "./carriers.js";

const SYMBOL = { eur: "€", gbp: "£", usd: "$", cad: "C$", aud: "A$" };
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const LINK = 'rel="sponsored nofollow noopener" target="_blank"';

/** Escape for HTML text and attribute values: every string that comes from data goes through this. */
export const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

// |v| scaled by 10^dec and rounded half up (written out: toLocaleString/toFixed round differently from Python)
const halfUp = (v, dec) => Math.floor(Math.abs(v) * 10 ** dec + 0.5);
export const group = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ",");

/** 4.65 -> "4.7": a plain number with dec decimals, half up. */
export function fixed(v, dec = 1) {
  const n = halfUp(v, dec), f = 10 ** dec;
  return (v < 0 && n ? "-" : "") + Math.floor(n / f) + (dec ? "." + String(n % f).padStart(dec, "0") : "");
}

/** 2 -> "2", 2.5 -> "2.5". */
export const pct = (v) => fixed(v, 1).replace(/\.0$/, "");

/** Symbol + en-GB grouping: €1,049 (headline) or €1,049.00 (dec, receipt lines); "−" for a negative; "–" for none. */
export function money(v, cur, dec = false) {
  if (v === null || v === undefined) return "–";
  const d = dec ? 2 : 0, f = 10 ** d, n = halfUp(v, d);
  return (v < 0 && n ? "−" : "") + SYMBOL[cur] + group(Math.floor(n / f)) + (dec ? "." + String(n % f).padStart(2, "0") : "");
}

const rom = (gb) => (+gb >= 1024 && +gb % 1024 === 0 ? `${+gb / 1024} TB` : `${gb} GB`);
/** '12/256' -> ['12 GB', '256 GB']; null for "base" (the store doesn't list RAM/storage). */
export function memParts(st) {
  const p = (st || "").split("/");
  return p.length === 2 ? [`${esc(p[0])} GB`, rom(esc(p[1]))] : null;
}
const NOMEM = "RAM/storage not listed";
export const memLabel = (st) => { const p = memParts(st); return p ? `${p[0]} · ${p[1]}` : NOMEM; };
export const memText = (st) => { const p = memParts(st); return p ? `${p[0]} RAM · ${p[1]} storage` : NOMEM; };
export const memShort = (st) => { const p = memParts(st); return p ? `${p[0]} + ${p[1]}` : NOMEM; };
/** '12/256' -> '12 + 256', '16/1024' -> '16 + 1 TB' (home gap line). */
export function memTiny(st) {
  const p = (st || "").split("/");
  return p.length === 2 ? `${esc(p[0])} + ` + (+p[1] >= 1024 ? rom(p[1]) : esc(p[1])) : NOMEM;
}
const memKey = (st) => st.split("/").map(Number);
const memCmp = (a, b) => (memKey(a)[1] - memKey(b)[1]) || (memKey(a)[0] - memKey(b)[0]);

const ts = (iso) => new Date(iso);
/** '2026-10-30T14:05:00Z' -> '30 Oct, 14:05 UTC'. */
export function stamp(iso) {
  if (!iso) return "";
  const d = ts(iso);
  return `${d.getUTCDate()} ${MON[d.getUTCMonth()]}, ${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")} UTC`;
}
/** Whole days between the store's last check and now (both ISO, UTC). */
export const daysAgo = (iso, now) => (!iso || !now ? null : Math.floor((ts(now) - ts(iso)) / 864e5));
/** '2026-10-02' -> 'Oct 2026'. */
export function month(iso) {
  if (!iso) return "";
  const [y, m] = iso.slice(0, 7).split("-");
  return `${MON[+m - 1]} ${y}`;
}
/** [5, 9] -> '5–9 days'. */
export const daysText = (d) => (!d || !d.length ? "delivery time not stated" : d[0] === d[1] ? `${d[0]} days` : `${d[0]}–${d[1]} days`);
/** A row's delivery time, with the store's dated notice: '12–19 days, likely after Christmas'. */
const deliveryText = (r) => daysText(r.days) + (r.days && r.daysNote ? `, ${r.daysNote}` : "");
const cap = (t) => t.slice(0, 1).toUpperCase() + t.slice(1);

/** What a store row's total leaves out or includes, in words. */
export function caveat(r, s) {
  const x = [];
  if (r.ship === null) x.push("shipping not listed");
  else if (r.shipMin) x.push("shipping from " + money(r.ship, s.cur));
  if (r.adj === null) x.push(PAY_BY[s.pay] + " fee unknown");
  if (r.duties === true) x.push(r.taxName + " paid by store");
  else if (r.taxEst === null) x.push(r.taxName + " not estimated");
  else if (r.duties === false) x.push("incl. ≈" + money(r.taxAdded, s.cur) + " " + r.taxName);
  else x.push(r.taxName + " not stated, may add ≈" + money(r.taxEst, s.cur));
  return x.join(" · ");
}

// the verdict's "why this one": [bold lead, rest]
function why(best, pick, s) {
  const ok = pick.filter((r) => r.state === "ok");
  const cheaper = ok.filter((r) => r.total < best.total).sort((a, b) => a.total - b.total);
  if (cheaper.length) {
    const c = cheaper[0];
    const gaps = [["shipping", c.ship === null], ["import tax", c.unknown % 2 === 1]].filter(([, o]) => o).map(([g]) => g).join(" or ");
    return ["Why this one:", `the lowest total where shipping and import tax are settled. ${c.store} lists ${money(c.total, s.cur)} but doesn't say what ${gaps} will add.`];
  }
  if (ok.length > 1) return ["Why this one:", `the lowest total of ${ok.length} stores for this version and memory.`];
  return ["Only one store", "we check sells this version and memory."];
}

const httpsLink = (r) => typeof r.link === "string" && /^https:\/\//.test(r.link);   // offers.py drops any other link
const go = (r, cls) => !httpsLink(r) ? "" : `<a class="${cls}" href="${esc(r.link)}" ${LINK}>View at ${esc(r.store)}<span aria-hidden="true"> ↗</span></a>`;
const total = (r, s) => (r.approx ? "≈" : "") + money(r.total, s.cur) + (r.tail ? `<small>${esc(r.tail)}</small>` : "");
const memDiv = (st) => { const p = memParts(st); return `<div class="mem">${p ? `<b>${p[0]}</b> RAM · <b>${p[1]}</b> storage` : NOMEM}</div>`; };
const edCls = (e) => (e === "china" ? "cn" : "gl");

// a price box's network line, n = carriers.js boxLine(...): {tone, text}; tone "pick" asks for a country with a button that
// opens the settings sheet (settings.js: any [data-prefs]); null: no line
const netLine = (n) => (!n ? "" : n.tone === "pick"
  ? '<p class="net pick">Networks: <button type="button" data-prefs>choose your country</button></p>'
  : `<p class="net ${esc(n.tone)}">${esc(n.text)}</p>`);

/** One version's best current price at the picked memory (storage): version, memory, price, store, settled mark or what is
 *  left out, store link; on the cheaper box of two settled prices, the "less" line. No ok row at that memory: the state
 *  text if the version has rows there, else "Not sold with <memory>" and a button to the nearest memory it is sold with.
 *  sw = false: the plain box for a page with no version switch (no toggle button, no "means" link; the nearest button stays).
 *  net: how this version does on the visitor's country's networks, right after the select button (and the nearest button),
 *  before the "means" link. */
export function priceBox(rows, edition, storage, s, labels, on = false, sw = true, net = null) {
  // storage "base" (an offer with no listed memory) names no memory the other version could lack: its box shows its own best current offer
  const b = bestOf(rows, edition, storage) || (storage === "base" ? bestOf(rows, edition) : null), other = bestOf(rows, edition === "china" ? "global" : "china", storage), cls = edCls(edition);
  const lab = `<div class="lab">${esc(labels[edition])} version</div>`;
  // the select button is a toggle (its links and the nearest button sit beside it, not inside it)
  const tabOpen = sw ? `<button type="button" class="pickbtn" data-e="${edition}" aria-pressed="${on ? "true" : "false"}" aria-controls="pick-panel" id="tab-${edition}">` : "";
  const tabClose = sw ? "</button>" : "";
  const root = `<div class="side ${cls}${sw && on ? " on" : ""}`;
  if (!b) {
    const all = rows.filter((r) => r.edition === edition);
    let pool = all.filter((r) => r.storage === storage);
    // no row at this memory and no current price anywhere: the whole version's state, as before the memory pick
    if (!pool.length && !all.some((r) => r.state === "ok")) pool = all;
    const none = (txt, dash = true) => `${root} none" data-block="price_box" data-e="${edition}">${tabOpen}${lab}${dash ? '<div class="big num">–</div>' : ""}<p class="st">${txt}</p>${tabClose}`;
    // every listing sold out: other settings would not help, so say so
    if (pool.length) return none(pool.every((r) => r.state === "soldout") ? "Sold out at every store we check" : "No current price for your settings") + netLine(net) + "</div>";
    if (!all.length) return none("No current price for your settings") + netLine(net) + "</div>";
    const nm = nearestMemory(rows, edition, storage);
    const nb = nm && bestOf(rows, edition, nm);
    return none(`Not sold with ${memShort(storage)}`, false) +
      (nm ? `<button type="button" class="near" data-m="${esc(nm)}">Nearest: ${memShort(nm)} · ${nb.approx ? "≈" : ""}${money(nb.total, s.cur)}<span aria-hidden="true">&nbsp;→</span></button>` : "") + netLine(net) + "</div>";
  }
  return `${root}" data-block="price_box" data-e="${edition}">${tabOpen}` +
    lab + memDiv(b.storage) + `<div class="big num">${b.approx ? "≈" : ""}${money(b.total, s.cur)}</div>` +
    (storage !== "base" && b.storage !== "base" && b.settled && other && other.settled && b.total < other.total ? `<p class="less">${b.approx || other.approx ? "≈" : ""}${money(other.total - b.total, s.cur)} less</p>` : "") +
    `<p class="st">at <b>${esc(b.store)}</b></p>` +
    (b.settled ? '<span class="ok">✓ delivered, tax settled</span>' : `<span class="unk">${esc(cap(b.left))} not included</span>`) + tabClose + netLine(net) +
    (sw && edition === "china" ? `<a class="means-link" href="#means-h">${esc(labels.means)}</a>` : "") + go(b, "go") + "</div>";
}

/** Above the boxes: one chip per memory either version has a row for (no "base"), smallest first, sizes only; a memory
 *  neither has a current price for is disabled. "" when there is none. */
export function memChips(rows, storage, s) {
  const sts = [...new Set(rows.filter((r) => r.storage !== "base").map((r) => r.storage))].sort(memCmp);
  if (!sts.length) return "";
  return '<div class="mems" data-block="mem_chips" role="group" aria-label="Memory">' + sts.map((st) =>
    `<button type="button" data-m="${esc(st)}" aria-pressed="${st === storage ? "true" : "false"}"${rows.some((r) => r.state === "ok" && r.storage === st) ? "" : " disabled"}>${memShort(st)}</button>`).join("") + "</div>";
}

/** The details panel under the picked version's box: row = bestOf(rows, edition, storage); pick = every row of that version and memory. */
export function verdict(row, pick, s, labels, now = null) {
  const ed = row ? row.edition : pick.length ? pick[0].edition : null;
  const open = `<section class="verdict panel" id="pick-panel" role="region"${ed ? ` aria-labelledby="tab-${esc(ed)}"` : ""} data-block="verdict">`;
  if (!row || row.state !== "ok") return open + '<p class="q">No store we check has a current price for this version and memory.</p></section>';
  const t = row.trust || {}, rv = t.reviews, w = why(row, pick, s);
  return open + `<div class="what"><span class="vpill ${edCls(row.edition)}">${esc(labels[row.edition])} version</span><span class="mpill">${memText(row.storage)}</span></div>` +
    `<p class="q">${row.settled ? "Cheapest delivered" : "Lowest total we can work out"}</p><div class="total num">${total(row, s)}</div>` +
    `<p class="who">at <b>${esc(row.store)}</b> · ${row.days ? "arrives in " + esc(deliveryText(row)) : "delivery time not stated"}</p>` +
    `<p class="why"><b>${esc(w[0])}</b> ${esc(w[1])}</p><ul class="badges">` +
    (row.promoAmt > 0.005 ? `<li class="sale">${pct(row.promoPct)}% ${esc((row.promoLabel || "sale").toLowerCase())} applied</li>` : "") +
    (rv ? `<li>★ ${fixed(rv.score, 1)} on ${esc(rv.source)} (${group(rv.count)})</li>` : "") +
    (row.duties === true ? `<li>${esc(cap(row.taxName))} paid by store</li>` : "") +
    `<li>${t.warranty_months ? esc(t.warranty_months) + "-month store warranty" : "Warranty not stated"}</li>` +
    (t.returns_days ? `<li>${esc(t.returns_days)}-day returns</li>` : "") + "</ul>" + go(row, "cta") +
    `<p class="fine">${row.checked ? `Price checked ${stamp(row.checked)}. ` : ""}Affiliate link: we may earn a commission; it never changes the order.</p></section>`;
}

/** '2026-11-12' -> '12 Nov' (blocks.py short_day). */
export const shortDay = (iso) => (iso ? `${+iso.slice(8, 10)} ${MON[+iso.slice(5, 7) - 1]}` : "");

/** The price trend under the details panel (view.js priceTrend numbers; null: ""): the 30-day range with a marker, where
 *  today's price sits, how it moved, the link to the full history. Short history: only the "too short" sentence. */
export function priceTrendBlock(t, s, histHref) {
  if (!t) return "";
  const open = '<section class="trend" data-block="price_trend" aria-label="Recent price">';
  const link = `<p class="tlink"><a href="${esc(histHref)}">Full price history →</a></p></section>`;
  if (t.short) return open + (t.recent_gap ? '<p class="tshort">Not enough recent price history for this version and memory to judge yet.</p>'
    : `<p class="tshort">Price history for this version and memory starts on ${shortDay(t.first_day)}, too short to judge yet.</p>`) + link;
  const ap = t.approx ? "≈" : "", m = (v) => ap + money(v, s.cur);
  const same = t.high === t.low, from = shortDay(t.since_day);
  let out = open;
  if (same) out += `<p class="trange">Same price ${t.full_window ? "for 30 days" : "since " + from}</p>`;
  else {
    const at = Math.floor(Math.min(Math.max(((t.now - t.low) / (t.high - t.low)) * 100, 0), 100) + 0.5);
    out += `<p class="trange">${m(t.now)} · low ${m(t.low)} – high ${(t.high_approx ? "≈" : "") + money(t.high, s.cur)}</p><div class="tbar" aria-hidden="true"><i style="--at:${at}%"></i></div>`;
    out += t.is_low ? `<p class="tpos">Lowest price ${t.full_window ? "in 30 days" : "since " + from}</p>`
      : `<p class="tpos">${m(t.now - t.low)} above its ${t.full_window ? "30-day low" : "low since " + from} (${m(t.low)} on ${shortDay(t.low_day)} at ${esc(t.low_store)})</p>`;
    if (t.change_pct !== null && t.change_pct !== undefined) {
      const c = t.change_pct, span = t.since_first ? `since first listed (${shortDay(t.first_day)})` : t.full_window ? null : `since ${from}`;
      out += Math.abs(c) < 1 ? `<p class="tmove">About the same ${span || "over the last 30 days"}</p>`
        : `<p class="tmove">${c > 0 ? "Up" : "Down"} ${fixed(Math.abs(c), 0)}% ${span || "in the last 30 days"}</p>`;
    }
  }
  const w = t.change_7d;
  if (w !== null && w !== undefined && Math.abs(w) >= 2) out += `<p class="tweek">${w > 0 ? "Up" : "Down"} ${fixed(Math.abs(w), 0)}% in the last 7 days</p>`;
  return out + link;
}

const seg = (v, c) => (v > 0 ? `<span style="flex:${fixed(v, 1)};background:var(${c})"></span>` : "");
const dt = (c, label) => `<dt><i style="background:var(${c})"></i>${label}</dt>`;

/** How the total adds up: cost bar, store price, sale, payment, shipping, import tax, "You pay at the door". */
export function receipt(row, s, labels) {
  const open = '<section class="receipt" data-block="receipt" aria-label="How the total adds up">';
  if (!row || row.state !== "ok") return open + "</section>";   // never a stale, sold-out, undelivered or unpayable row
  const fee = row.adjAmt > 0 ? row.adjAmt : 0, d = (v) => money(v, s.cur, true);
  const tax = row.duties === true ? "paid by the store" : row.taxEst === null ? "not estimated" : row.duties === false ? "≈" + d(row.taxAdded) : `not stated (≈${money(row.taxEst, s.cur)} if due)`;
  return open + `<h2>How ${money(row.total, s.cur)} adds up</h2><div class="costbar" aria-hidden="true">` +
    seg(row.base, "--bar-phone") + seg(fee, "--bar-fee") + seg(row.ship || 0, "--bar-ship") + seg(row.taxAdded, "--bar-tax") + "</div><dl>" +
    dt("--bar-phone", "Store price") + `<dd>${d(row.list)}</dd>` +
    (row.promoAmt > 0.005 ? dt("--bar-promo", `${esc(row.promoLabel || "Sale")}, ${pct(row.promoPct)}% off at checkout`) + `<dd class="neg">−${d(row.promoAmt)}</dd>` : "") +
    dt("--bar-fee", "Paying by " + esc(PAY_BY[s.pay])) + `<dd>${row.adj === null ? "unknown" : row.adjAmt ? d(row.adjAmt) : "no fee"}</dd>` +
    dt("--bar-ship", "Shipping to " + PLACE[s.region]) + `<dd>${row.ship === null ? "not listed" : row.ship === 0 ? "free" : (row.shipMin ? "from " : "") + d(row.ship)}</dd>` +
    dt("--bar-tax", esc(cap(row.taxName))) + `<dd>${tax}</dd>` +
    `<dt class="sum">You pay at the door</dt><dd class="sum">${row.approx ? "≈" : ""}${d(row.total)}${row.tail ? `<small>${esc(row.tail)}</small>` : ""}</dd></dl></section>`;
}

/** One store in a list, by its state: ok, nopay, stale, nodelivery (no price), soldout (no store link). now: ISO, UTC. */
export function storeRow(row, s, labels, now = null) {
  const st = row.state;
  let c;
  if (st === "nodelivery") c = "Doesn't deliver to " + PLACE[s.region];
  else if (st === "soldout") c = "Sold out";
  else if (st === "stale") { const n = daysAgo(row.checked, now); c = n !== null ? `price from ${n}${n === 1 ? " day ago" : " days ago"}` : "price from an earlier check"; }
  else if (st === "nopay") c = "Doesn't take " + esc(PAY_BY[s.pay]);
  else c = esc(deliveryText(row) + " · " + caveat(row, s)) + (row.trust && row.trust.reviews ? " · ★ " + fixed(row.trust.reviews.score, 1) : "");
  return `<li${st !== "ok" ? ` class="${st}"` : ""} data-block="store_row" data-state="${st}"><span class="s">${esc(row.store)}` +
    (row.promoAmt > 0.005 && st !== "nodelivery" ? `<span class="promo">${pct(row.promoPct)}% sale</span>` : "") + "</span>" +
    (st !== "nodelivery" ? `<span class="t num">${st === "soldout" ? money(row.total, s.cur) : total(row, s)}</span>` : "") +
    `<span class="c">${c}</span>` + (["ok", "nopay", "stale"].includes(st) ? go(row, "g") : "") + "</li>";
}

/** Stores for one version and memory, in view.rows order; the sold-out ones apart under "Sold out at". */
export function storeList(rows, s, labels, now = null) {
  const main = rows.filter((r) => r.state !== "soldout"), sold = rows.filter((r) => r.state === "soldout"), li = (rs) => rs.map((r) => storeRow(r, s, labels, now)).join("");
  return '<div class="stores" data-block="store_list">' + (main.length ? `<ul class="offers">${li(main)}</ul>` : "") +
    (sold.length ? `<h3 class="soldout-h">Sold out at</h3><ul class="offers soldout-list">${li(sold)}</ul>` : "") + "</div>";
}

/** Pinned at the bottom once the price boxes scroll away; the page shows and hides it. "" without a row. */
export function buyBar(row, s, labels) {
  if (!row || row.state !== "ok" || !httpsLink(row)) return "";   // never a stale, sold-out, undelivered or unpayable row, or no link
  return `<div class="buybar" data-block="buy_bar" hidden><div class="bb-t"><span class="bb-l1"><b class="num">${row.approx ? "≈" : ""}${money(row.total, s.cur)}</b>` +
    `<b class="bb-w">${esc(labels[row.edition])} · ${memShort(row.storage)}</b></span><span>${row.tail ? esc(row.tail) + " · " : ""}${esc(row.store)}</span></div>` +
    `<a class="bb-go" href="${esc(row.link)}" ${LINK} aria-label="View deal at ${esc(row.store)}">View deal<span aria-hidden="true"> ↗</span></a></div>`;
}

// one version's cell in a home row; the version label has a span of its own, the only text set in capitals. The cost
// tail ("+ tax?") sits after the amount, not inside it, so it wraps as a whole on a narrow screen.
const cell = (b, e, s, labels) => (b
  ? `<span class="p ${edCls(e)}"><span class="lab">${esc(labels[e])}</span><b class="num">${b.approx ? "≈" : ""}${money(b.total, s.cur)}</b>${b.tail ? `<small>${esc(b.tail)}</small>` : ""}<span class="mem">${memLabel(b.storage)}</span><span class="at">at ${esc(b.store)}</span></span>`
  : `<span class="p none ${edCls(e)}"><span class="lab">${esc(labels[e])}</span><b>–</b></span>`);

/** A phone on the home list: small photo, name, launch month, key specs, the name a version is sold under, then a cell per
 *  version the phone is made in (China red, Global blue: its best current price, memory and store; "–" without a price),
 *  the gap, and how many stores sell it ("China only" for a one-version phone). phone: {id, name, announced, ph?, sp?,
 *  eds?, sa?}. */
export function homeRow(phone, rows, s, labels, root = "", marks = []) {
  const g = gap(rows), n = new Set(rows.filter((r) => r.state === "ok").map((r) => r.store)).size, eds = phone.eds || ["china", "global"];
  const shown = ["china", "global"].filter((e) => eds.includes(e));
  return `<li class="pair" data-block="home_row" data-id="${esc(phone.id)}"><a href="${esc(root)}phones/${esc(phone.id)}">` +
    (phone.ph ? `<img class="ph" src="${esc(root)}${esc(phone.ph)}" width="58" height="72" alt="" loading="lazy" decoding="async">` : "") +
    `<span class="nm">${esc(phone.name)}<small>${month(phone.announced)}</small></span>` + (phone.sp ? `<span class="sp">${esc(phone.sp)}</span>` : "") +
    Object.entries(phone.sa || {}).map(([e, other]) => `<span class="aka">${esc(labels[e])} version sold as <b>${esc(other)}</b></span>`).join("") +
    `<span class="two${shown.length === 1 ? " one" : ""}">${shown.map((e) => cell(bestOf(rows, e), e, s, labels)).join("")}</span>` +
    `<span class="ft">${g ? `<span class="gap">${esc(g.diff >= 0 ? labels.china : labels.global)} ${money(Math.abs(g.diff), s.cur)} less at ${memTiny(g.storage)}</span>` : ""}` +
    `<span class="meta">${n ? `${n} ${n === 1 ? "store" : "stores"}` : "No current price"}${shown.length === 1 ? ` · ${esc(labels[shown[0]])} only` : ""}</span></span></a>` +
    (marks.length ? `<span class="marks">${marks.map((m) => `<span class="mark ${esc(m.kind)}">${esc(m.text)}</span>`).join("")}</span>` : "") + "</li>";
}

/** Priced rows (ok, nopay, stale) as [rank, row] in view.rows order, then sorted by "total" or "list" (stable). */
export function ledgerRows(rows, sort = "rank") {
  const lr = rows.filter((r) => ["ok", "nopay", "stale"].includes(r.state)).map((r, i) => [i + 1, r]);
  return sort === "total" || sort === "list" ? lr.sort((a, b) => a[1][sort] - b[1][sort]) : lr;
}

/** Every priced offer with the parts of its total as columns and its rank; sort: rank | total | list. "" when none. */
export function ledger(rows, s, labels, sort = "rank") {
  const lr = ledgerRows(rows, sort);
  if (!lr.length) return "";
  const d = (v) => money(v, s.cur, true);
  const th = (key, label) => `<th scope="col"${sort === key ? ' aria-sort="ascending"' : ""}><button type="button" data-s="${key}">${label}</button></th>`;
  const td = (v, cls = "") => `<td${cls ? ` class="${cls}"` : ""}>${v}</td>`;
  return '<table class="lt" data-block="ledger"><thead><tr><th scope="col">Store · version · memory</th>' + th("list", "Store price") +
    `<th scope="col">Sale</th><th scope="col">${esc(cap(PAY_BY[s.pay]))}</th><th scope="col">Shipping</th><th scope="col">${esc(cap(lr[0][1].taxName))}</th>` +
    th("total", "Total") + th("rank", "Rank") + "</tr></thead><tbody>" + lr.map(([n, r]) =>
      `<tr${r.state !== "ok" ? ` class="${r.state}"` : ""}><td>${esc(r.store)} · ${esc(labels[r.edition])} · ${memLabel(r.storage)}` +
      (r.state === "stale" ? " <small>older price</small>" : r.state === "nopay" ? ` <small>doesn't take ${esc(PAY_BY[s.pay])}</small>` : "") + "</td>" +
      td(d(r.list)) + (r.promoAmt > 0.005 ? td("−" + d(r.promoAmt), "p") : td("–")) +
      (r.adj === null ? td("?", "q") : td(r.adjAmt ? d(r.adjAmt) : "no fee")) +
      (r.ship === null ? td("not listed", "q") : td(r.ship === 0 ? "free" : (r.shipMin ? "from " : "") + d(r.ship))) +
      (r.duties === true ? td("store pays") : r.taxEst === null ? td("not estimated") : r.duties === false ? td("+" + d(r.taxAdded)) : td("not stated", "q")) +
      td((r.approx ? "≈" : "") + d(r.total) + (r.unknown ? "+" : ""), "tot") + td(n) + "</tr>").join("") + "</tbody></table>";
}

/** The bands bullet and Specs lines: how the phone version does on the networks of the visitor's country; no summary
 *  (no country yet) asks for the country. */
export const carrierSummary = (sum, s) => '<span class="csum" data-block="carrier_summary">' +
  (sum ? esc(sum.text) : '<a href="#carrier">Pick your country to check its networks</a>') + "</span>";

const BY_NAME = Object.entries(COUNTRY_NAMES).sort((a, b) => (a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : 0));

const NET = (doc, picked) => (doc && picked ? doc.networks.find((n) => n.id === String(picked).split("|")[0]) || null : null);
const sel = (on) => (on ? " selected" : "");

/** The network select of "Check your carrier" (inside .cc-nets): "" without a country file; "Choose your network" is
 *  selected until `picked` ("<network id>" or "<network id>|<virtual carrier>") names a network of the file. */
export const carrierNets = (doc, picked) => !doc ? "" :
  '<label>Your network <select id="cc-net">' + `<option value=""${sel(!NET(doc, picked))}>Choose your network</option>` +
  doc.networks.map((n) => `<option value="${esc(n.id)}"${sel(picked === n.id)}>${esc(n.name)}</option>` +
    n.mvnos.map((m) => `<option value="${esc(n.id)}|${esc(m)}"${sel(picked === n.id + "|" + m)}>&nbsp;&nbsp;${esc(m)} — on ${esc(n.name)}</option>`).join("")).join("") +
  "</select></label>";

/** The verdicts (inside .cc-out, a live region): "On Telekom:" or "On congstar (Telekom):", one card per version, the
 *  caveat; "" until a network is picked. bands: {version: {lte, nr} | null}. */
export function carrierOut(doc, bands, picked, labels) {
  const net = NET(doc, picked);
  if (!net) return "";
  const i = picked.indexOf("|");
  return `<p class="cc-on">On ${esc(i < 0 ? net.name : picked.slice(i + 1) + " (" + net.name + ")")}:</p><div class="cc-cards">` +
    Object.entries(bands).map(([e, bd]) => {
      const v = carrierVerdict(bd, net, doc.bands);
      return `<p class="cv ${e === "china" ? "cn" : "gl"}" data-kind="${v.kind}"><b>${esc(labels[e])}</b> <span>${esc(v.text)}</span></p>`;
    }).join("") + "</div><p class=\"cc-note\">Bands only: calls over 4G (VoLTE) and Wi-Fi calling depend on the network supporting the phone, which we can't check.</p>";
}

/** The country select (inside .cc-country): only when the settings give no country; it sets this picker only. */
export const carrierCountry = (doc, s) => countryFor(s) ? "" : `<label>Country <select id="cc-country"><option value=""${sel(!doc)}>Choose country</option>` +
  BY_NAME.map(([c, n]) => `<option value="${esc(c)}"${sel(doc && doc.country === c)}>${esc(n)}</option>`).join("") + "</select></label>";

/** "Check your carrier" under Specs. doc: the country's carrier file or null; bands: {version: {lte, nr} | null}; picked:
 *  the option value or null, which shows no verdict. The page repaints .cc-country, .cc-nets and .cc-out in place
 *  (carrierCountry, carrierNets, carrierOut). */
export function carrierCheck(doc, bands, picked, labels, s) {
  return '<section id="carrier" class="carrier" data-block="carrier_check" aria-labelledby="carrier-h" hidden><h3 id="carrier-h">Check your carrier</h3><div class="cc-pick">' +
    `<div class="cc-country">${carrierCountry(doc, s)}</div><div class="cc-nets">${carrierNets(doc, picked)}</div></div>` +
    `<div class="cc-out" aria-live="polite" aria-atomic="true">${carrierOut(doc, bands, picked, labels)}</div></section>`;
}
