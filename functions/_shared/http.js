// Shared by the Pages Functions. build/_headers covers static files only, so their answers carry these themselves.
export const HEADERS = { "cache-control": "no-store", "x-content-type-options": "nosniff", "referrer-policy": "strict-origin-when-cross-origin",
  "x-robots-tag": "noindex" };

/** False when a browser says another site sent this request: a page elsewhere could post through its visitors, hiding
 * a flood behind many addresses. Tools that send neither header pass (they could write any header anyway). */
export function fromThisSite(request) {
  const site = request.headers.get("sec-fetch-site"), origin = request.headers.get("origin");
  return (!site || site === "same-origin") && (!origin || origin === new URL(request.url).origin);
}

/** a === b without answering sooner the earlier they differ: compares their SHA-256 digests in full. */
export async function sameSecret(a, b) {
  const digest = async (s) => new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)));
  const [x, y] = [await digest(a), await digest(b)];
  return x.reduce((diff, v, i) => diff | (v ^ y[i]), 0) === 0;
}
