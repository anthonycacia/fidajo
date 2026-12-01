/**
 * "Near me" support: look up an approximate location and measure how close a job is.
 * Lookups are opt-in (button click). Prefer the same-origin /api/public/geo endpoint
 * (server resolves the visitor IP) so browser CSP / CORS / rate-limits don't force a
 * coarse timezone guess. Client IP-geo providers remain as fallback; timezone is last resort.
 */

const STORE_KEY = "fidajo_geo_v2";

const STATE_CODES = {
  alabama: "AL", alaska: "AK", arizona: "AZ", arkansas: "AR", california: "CA", colorado: "CO",
  connecticut: "CT", delaware: "DE", "district of columbia": "DC", florida: "FL", georgia: "GA",
  hawaii: "HI", idaho: "ID", illinois: "IL", indiana: "IN", iowa: "IA", kansas: "KS", kentucky: "KY",
  louisiana: "LA", maine: "ME", maryland: "MD", massachusetts: "MA", michigan: "MI", minnesota: "MN",
  mississippi: "MS", missouri: "MO", montana: "MT", nebraska: "NE", nevada: "NV",
  "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
  "north carolina": "NC", "north dakota": "ND", ohio: "OH", oklahoma: "OK", oregon: "OR",
  pennsylvania: "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
  tennessee: "TN", texas: "TX", utah: "UT", vermont: "VT", virginia: "VA", washington: "WA",
  "west virginia": "WV", wisconsin: "WI", wyoming: "WY",
};

/** Cities that share a labour market; matching any of them counts as "your metro". */
const METROS = [
  ["boston", "somerville", "cambridge", "maynard", "waltham", "brookline", "quincy", "worcester"],
  ["san francisco", "berkeley", "oakland", "san jose", "palo alto", "mountain view", "menlo park"],
  ["new york", "brooklyn", "jersey city", "newark"],
  ["washington", "arlington", "alexandria", "bethesda"],
  ["seattle", "bellevue", "redmond"],
  ["los angeles", "santa monica", "pasadena"],
];

/** Last-resort guess from the browser timezone: [city, state/region code, country]. */
const TZ_GUESS = {
  "America/New_York": ["New York", "NY", "US"], "America/Detroit": ["Detroit", "MI", "US"],
  "America/Chicago": ["Chicago", "IL", "US"], "America/Denver": ["Denver", "CO", "US"],
  "America/Phoenix": ["Phoenix", "AZ", "US"], "America/Los_Angeles": ["Los Angeles", "CA", "US"],
  "America/Anchorage": ["Anchorage", "AK", "US"], "Pacific/Honolulu": ["Honolulu", "HI", "US"],
  "America/Toronto": ["Toronto", "ON", "CA"], "Europe/London": ["London", "", "GB"],
  "Europe/Berlin": ["Berlin", "", "DE"], "Asia/Kolkata": ["Bengaluru", "", "IN"],
};

/** Browser-side fallbacks if /api/public/geo is unavailable. */
const PROVIDERS = [
  ["ipwho.is", "https://ipwho.is/", (j) => j.success
    ? { city: j.city, region: j.region, code: j.region_code, country: j.country_code } : null],
  ["geojs.io", "https://get.geojs.io/v1/ip/geo.json", (j) => j.city || j.region
    ? { city: j.city, region: j.region, code: STATE_CODES[(j.region || "").toLowerCase()], country: j.country_code } : null],
];

const norm = (s) => String(s || "").toLowerCase().replace(/\bcity\b/g, "").replace(/[^a-z ]/g, "").trim();

async function tryProvider([name, url, parse]) {
  try {
    const res = await fetch(url, { signal: AbortSignal.timeout(3500), cache: "no-store" });
    if (!res.ok) return null;
    const hit = parse(await res.json());
    return hit && (hit.city || hit.code) ? { ...hit, via: name } : null;
  } catch { return null; }
}

async function tryServerGeo() {
  try {
    const res = await fetch("/api/public/geo", {
      credentials: "same-origin",
      cache: "no-store",
      signal: AbortSignal.timeout(4000),
    });
    if (!res.ok) return null;
    const j = await res.json();
    if (!j || !(j.city || j.code || j.region)) return null;
    return {
      city: j.city, region: j.region, code: j.code, country: j.country,
      via: "server", approx: false,
    };
  } catch { return null; }
}

function timezoneGuess() {
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const g = TZ_GUESS[tz];
  return g ? { city: g[0], region: g[1], code: g[1], country: g[2], via: "timezone", approx: true } : null;
}

/** Resolve the visitor's approximate location (cached for the tab session; timezone guesses are not cached). */
export async function detectGeo() {
  try {
    const cached = JSON.parse(sessionStorage.getItem(STORE_KEY));
    // Never reuse a coarse timezone guess — retry IP lookup next click.
    if (cached && !cached.approx) return cached;
  } catch { /* ignore */ }

  let geo = await tryServerGeo();
  if (!geo) {
    for (const p of PROVIDERS) {
      geo = await tryProvider(p);
      if (geo) break;
    }
  }
  geo = geo || timezoneGuess();
  if (geo && !geo.approx) {
    try { sessionStorage.setItem(STORE_KEY, JSON.stringify(geo)); } catch { /* ignore */ }
  }
  return geo;
}

export function geoLabel(geo) {
  const place = [geo.city, geo.code || geo.region].filter(Boolean).join(", ");
  return `${place || "your area"} (${geo.approx ? "timezone guess — IP lookup unavailable" : `via ${geo.via}`})`;
}

/** How close a job is to the visitor: { meter 0-100, text }. */
export function proximity(job, geo) {
  const jobCity = norm((job.city || "").split(",")[0]);
  const here = norm(geo.city);
  const onSite = job.city && job.city !== "Remote";
  if (onSite && jobCity && here && jobCity === here) return { meter: 96, text: `in ${job.city}` };
  if (onSite && jobCity && METROS.some((m) => m.includes(jobCity) && m.includes(here))) {
    return { meter: 90, text: `in your metro area (${job.city})` };
  }
  if (job.state && geo.code && job.state === geo.code) return { meter: 78, text: `in your state (${job.state})` };
  if (job.remote) return { meter: 72, text: "remote — reachable from anywhere" };
  if (job.country && geo.country && job.country === geo.country) return { meter: 45, text: "same country, different area" };
  if (!job.city) return { meter: 40, text: "location unclear" };
  return { meter: 18, text: "far from you" };
}
