/**
 * Pure scoring helpers for the Fidajo demo (no DOM access).
 *
 * Fit is a weighted blend of explainable axes (each 0-100, see AXES):
 *   interest — chosen topics appear in the title / tags / description
 *   values   — employer evidence (scripts/ethics.py) vs. the visitor's seek/avoid stances
 *              (counts toward Fit only once a stance is set)
 *   location — region and (optionally) distance from the visitor
 *   level    — seniority implied by the title vs. the level the visitor chose
 *   pay      — posted pay range vs. the visitor's minimum (counts toward Fit only once set)
 *   trust    — posting authenticity (computed server-side in scripts/trust.py)
 *   cyber    — URL + mail-auth hygiene derived from the trust signals
 */
import { DOMAINS } from "./domains.js";
import { proximity } from "./geo.js";
import { AVOID_AT, valueClashes, valuesForJob } from "./values-match.js";

export { AVOID_AT } from "./values-match.js";

/** Axis metadata: drives the radar glyph, legend and detail panel from one place. */
export const AXES = [
  { key: "interest", label: "Interest", short: "matches your topics",
    help: "Topics you picked show up in the title, tags or description." },
  { key: "values", label: "Values", short: "matches your ethics",
    help: "Employer evidence (name, Wikipedia blurb, posting) vs your Lift/Hide choices. Lift raises matches; Hide removes opposed employers and also raises matches; Off leaves the theme unused." },
  { key: "location", label: "Place", short: "matches where you want to work",
    help: "Fits your region; with Near me on, also how close the job is." },
  { key: "level", label: "Level", short: "matches your seniority",
    help: "Seniority in the job title (entry → director) vs. the experience level you chose." },
  { key: "pay", label: "Pay", short: "meets your minimum pay",
    help: "Posted annual pay range vs. your minimum: a range that reaches it counts partly, one that clears it fully. No pay listed scores low." },
  { key: "cyber", label: "Cyber", short: "link / email / DNS hygiene",
    help: "Apply link and company mail domain: HTTPS, no link shorteners, MX/SPF/DMARC present, no hidden instructions." },
  { key: "trust", label: "Trust", short: "employer & posting look legit",
    help: "Known job board, company name matches its domain, no scam or prompt-injection wording." },
];

/** True when this Tailor axis is unset — Fit ignores it; the match shape should pin to center (0). */
export function axisIdle(key, prefs = {}) {
  if (key === "interest") return !(prefs.domains || []).length;
  if (key === "values") {
    return !Object.values(prefs.values || {}).some((v) => v === "seek" || v === "avoid");
  }
  if (key === "location") return !prefs.region && !prefs.nearMe;
  if (key === "level") return !prefs.level;
  if (key === "pay") return !Number(prefs.minPay);
  return false; // cyber / trust always count
}

/**
 * Meters for radar + axis bars. Unset Tailor axes render as 0 (vertex at center)
 * even though Fit scoring may still use a neutral mid-value internally.
 */
export function shapeMeters(meters = {}, prefs = {}) {
  const out = { ...meters };
  for (const a of AXES) {
    if (axisIdle(a.key, prefs)) out[a.key] = 0;
  }
  return out;
}

export const PLACE_LABELS = {
  remote: "Remote-first",
  "us-northeast": "US Northeast",
  "us-west": "US West Coast",
  "us-other": "Elsewhere in the US",
  anywhere: "Anywhere",
};

export const LEVELS = [
  ["entry", "Entry level"], ["mid", "Mid level"], ["senior", "Senior"],
  ["lead", "Staff / principal"], ["director", "Director +"],
];

/** Minimum-pay choices (USD-equivalent, base pay). */
export const PAY_STEPS = [40, 50, 60, 70, 80, 90, 100, 125, 150, 200].map((k) => [k * 1000, `$${k}k+`]);

const kfmt = (v) => `$${Math.round(v / 1000)}k`;

// Mirrors scripts/money.py: symbols for common currencies, ISO code prefix for the rest.
const SYMBOLS = { USD: "$", GBP: "£", EUR: "€", INR: "₹", CAD: "C$", AUD: "A$", NZD: "NZ$", SGD: "S$" };

/** Pay range in the posting's own currency: "$120k–$150k", "£60k", "CHF 130k–150k", or "—". */
export function formatPay(job) {
  const lo = job.salary_min || job.salary_max, hi = job.salary_max || job.salary_min;
  if (!lo) return "—";
  const cur = job.salary_currency || "USD"; // legacy rows without a currency are USD
  const sym = SYMBOLS[cur];
  const k = (v) => `${Math.round(v / 1000)}k`;
  if (Math.round(lo / 1000) === Math.round(hi / 1000)) return sym ? `${sym}${k(lo)}` : `${cur} ${k(lo)}`;
  return sym ? `${sym}${k(lo)}–${sym}${k(hi)}` : `${cur} ${k(lo)}–${k(hi)}`;
}

/** Hover text for non-USD pay ("≈ $78k USD"); "" for USD or unlisted pay. */
export function usdHint(job) {
  const top = payUsd(job)[1];
  return top && job.salary_currency && job.salary_currency !== "USD" ? `≈ ${kfmt(top)} USD` : "";
}

/**
 * Approximate USD-equivalent [low, high] used for filtering, sorting and the Pay axis, so pay in
 * different currencies compares fairly. [0, 0] when no pay is listed. Falls back to the native
 * figures for catalogs that predate the pay_usd_* fields (those were USD-only).
 */
export function payUsd(job) {
  const lo = job.pay_usd_min ?? job.salary_min ?? job.salary_max ?? 0;
  const hi = job.pay_usd_max ?? job.salary_max ?? job.salary_min ?? 0;
  return [lo || hi, hi || lo];
}

/** Sort key: midpoint of the USD-equivalent range (0 when unlisted). */
export const payKey = (job) => { const [lo, hi] = payUsd(job); return (lo + hi) / 2; };

const KEYWORDS = Object.fromEntries(DOMAINS.map((d) => [d.key, d.words]));

export function inferCity(location) {
  const loc = (location || "").trim();
  if (!loc) return null;
  if (/\bremote\b/i.test(loc)) return "Remote";
  if (/all offices|anywhere|hybrid\s*[—-]|^united states$/i.test(loc)) return null;
  return loc.split(",")[0].trim() || null;
}

/** Seniority stated in a job title, or null when the title doesn't say. */
export function levelOf(title) {
  const t = ` ${(title || "").toLowerCase()} `;
  if (/\b(director|head of|vp|vice president|chief|supervisory)\b/.test(t)) return "director";
  if (/\b(staff|principal|lead|architect|distinguished)\b/.test(t)) return "lead";
  if (/\b(senior|sr|iii|iv)\b|gs-\d{4}-1[3-5]\b/.test(t)) return "senior";
  if (/\b(junior|jr|associate|entry|intern|graduate|trainee|apprentice|coordinator)\b/.test(t)) return "entry";
  return null;
}

function placeMatch(job, place) {
  if (place === "remote") return job.mode === "remote" ? "hard" : "miss";
  if (place === "us-northeast") return job.mode === "us-northeast" ? "hard" : job.mode === "remote" ? "soft" : "miss";
  if (place === "us-west") return job.mode === "us-west" ? "hard" : job.mode === "remote" ? "soft" : "miss";
  if (place === "us-other") return job.mode === "us-other" || job.mode === "remote" ? "soft" : "miss";
  return "soft"; // anywhere / unset
}

function interestMeter(job, domains) {
  if (!domains.length) {
    return { meter: 50, status: "neutral", why: "No interests chosen yet — neutral.", short: "Not set" };
  }
  const hay = `${job.title} ${job.blurb} ${(job.domains || []).join(" ")}`.toLowerCase();
  let pts = 0;
  const matched = [];
  for (const d of domains) {
    const tagged = (job.domains || []).includes(d);
    const hits = (KEYWORDS[d] || [d]).filter((k) => hay.includes(k));
    pts += (tagged ? 28 : 0) + Math.min(24, hits.length * 8);
    if (tagged || hits.length) matched.push(d);
  }
  return {
    meter: Math.max(8, Math.min(100, pts)),
    status: matched.length ? "ok" : "weak",
    why: matched.length ? `Interest overlap: ${matched.join(", ")}` : "Weak keyword overlap with your interests",
    short: matched.length ? matched.slice(0, 3).join(", ") : "Weak overlap",
  };
}

function locationMeter(job, p, ctx) {
  const geo = p.nearMe ? ctx.geo : null;
  if (!p.region && !geo) {
    return { meter: 60, status: "neutral",
      why: p.nearMe ? "Looking up your location…" : "No location preference set — neutral.",
      short: "Not set" };
  }
  let meter = 60;
  const bits = [];
  let status = "ok";
  if (p.region) {
    const pm = placeMatch(job, p.region);
    meter = { hard: 88, soft: 64, miss: 22 }[pm];
    if (pm === "miss") status = "weak";
    bits.push(`${PLACE_LABELS[p.region]} → ${pm === "hard" ? "fits" : pm === "soft" ? "partial" : "stretch"}`);
  }
  if (geo) {
    const px = proximity(job, geo);
    meter = p.region ? Math.round((meter + px.meter) / 2) : px.meter;
    bits.push(`Near you: ${px.text}`);
  }
  return { meter: Math.max(5, Math.min(100, meter)), status, why: bits.join(" · "), short: bits[0] || "Set" };
}

/**
 * Values fit. UI "Lift" = seek; UI "Hide …" = avoid (prefs keys unchanged).
 * Lift raises aligned evidence only. Hide also removes strong opposition via
 * valueClashes, and raises aligned evidence — the stronger stance.
 * Neutral (60) and left out of Fit until a stance is chosen.
 */
function valuesMeter(values, stances, dims) {
  const active = dims.filter((d) => stances[d.key] === "seek" || stances[d.key] === "avoid");
  if (!active.length) {
    return { meter: 60, active: false, status: "neutral",
      why: "No values chosen — neutral.", short: "Not set" };
  }
  let sum = 0;
  const bits = [];
  for (const d of active) {
    const [score = 0, pos = [], neg = []] = values?.[d.key] || [];
    if (stances[d.key] === "seek") {
      // Lift: soft boost only — never demotes opposed employers.
      sum += Math.max(0, score);
      if (score > 0) bits.push(`${d.label}: lifted (${pos.slice(0, 3).join(", ")})`);
    } else {
      // Hide: full pole for Fit; strong opposed rows are excluded by valueClashes.
      sum += score;
      if (score > 0) bits.push(`${d.label}: lifted (${pos.slice(0, 3).join(", ")})`);
      else if (score < 0) {
        bits.push(`${d.label}: ${score <= AVOID_AT ? "hidden clash" : "leans against"} (${neg.slice(0, 3).join(", ")})`);
      }
    }
  }
  return {
    meter: Math.round(50 + sum / active.length / 2),
    active: true,
    // "neutral" is reserved for Tailor-unset; no evidence on this job is still a set stance.
    status: bits.length ? "set" : "ok",
    why: bits.join(" · ") || "No signals yet for your stances (try Hide arms firms on Peace over arms, or keep Palestine solidarity on Hide targets).",
    short: bits.length ? bits[0] : "No signals yet",
  };
}

function levelMeter(job, want) {
  const have = levelOf(job.title);
  const label = (k) => LEVELS.find(([v]) => v === k)?.[1] || k;
  if (!want) {
    return { meter: 60, level: have, status: "neutral",
      why: "No experience level chosen — neutral.", short: "Not set" };
  }
  const order = LEVELS.map(([v]) => v);
  const gap = Math.abs(order.indexOf(have || "mid") - order.indexOf(want));
  let meter = [100, 62, 32, 14, 8][gap];
  if (!have) meter = Math.min(meter, 70); // title silent: less certain either way
  return {
    meter, level: have,
    status: gap <= 1 ? "ok" : "weak",
    why: have ? `Title reads ${label(have)}; you chose ${label(want)}`
      : `Title doesn't state a level (assumed mid); you chose ${label(want)}`,
    short: have ? `${label(have)} vs ${label(want)}` : `Assumed mid vs ${label(want)}`,
  };
}

/** Pay fit. Without a minimum the spoke still shows pay on a $40k–$200k scale, but Fit ignores it. */
function payMeter(job, minPay) {
  const [lo, hi] = payUsd(job);
  if (!lo) {
    return { meter: 25, status: "weak", why: "No pay listed in the posting.", short: "No pay listed" };
  }
  if (!minPay) {
    const mid = (lo + hi) / 2;
    return {
      meter: Math.round(Math.max(10, Math.min(95, 20 + ((mid - 40000) / 160000) * 75))),
      status: "neutral",
      why: `Pay ${formatPay(job)}${job.salary_currency && job.salary_currency !== "USD" ? ` (~${kfmt(mid)} USD)` : ""}`
        + " (set a minimum pay to count this toward Fit)",
      short: formatPay(job),
    };
  }
  let meter;
  if (lo >= minPay) meter = 100;
  else if (hi >= minPay) meter = 65 + (35 * (hi - minPay)) / (hi - lo); // range straddles your minimum
  else meter = Math.max(5, 60 * (hi / minPay) ** 4); // falls short: drops fast
  return {
    meter: Math.round(meter),
    status: meter >= 65 ? "ok" : "weak",
    why: `Pay ${formatPay(job)} vs. your ${kfmt(minPay)} minimum (USD equivalent)`,
    short: `${formatPay(job)} vs ${kfmt(minPay)}`,
  };
}

/** Cyber hygiene from URL + trust signals. Returns score, grade, and plain-language pills. */
export function cyberProfile(job) {
  const signals = job.trust?.signals || [];
  const joined = signals.join(" | ").toLowerCase();
  const url = job.url || "";
  const company = String(job.company || "").trim();
  let host = "";
  try { host = url ? new URL(url).hostname.replace(/^www\./i, "") : ""; } catch { /* ignore bad URL */ }
  let score = 48;
  const pills = [];
  const add = (delta, label, level, explain) => {
    score += delta;
    pills.push({ label, level, explain });
  };

  if (/^https:/i.test(url)) {
    add(12, "Secure link (HTTPS)", "ok", "The apply link uses HTTPS, so the connection is encrypted.");
  } else if (url) {
    add(-18, "Insecure link (no HTTPS)", "bad", "The apply link is not HTTPS — treat it cautiously.");
  } else {
    add(-10, "No apply link", "warn", "This sample or listing has no public apply URL to check.");
  }

  if (/known career host|structured source/.test(joined)) {
    add(18, "Known job board / ATS", "ok",
      host ? `The apply link is on a known careers host (${host}), which is normal.` : "Posted via a known careers system.");
  } else if (host) {
    add(0, "Custom apply website", "warn",
      `The apply link goes to ${host} instead of a big job board. That can be fine (company careers site) or worth a second look.`);
  }

  if (/shortener|chat-app/.test(joined) || /bit\.ly|tinyurl|t\.me/.test(host)) {
    add(-28, "Link shortener / chat app", "bad", "Short links and chat apps are a common scam pattern for fake hiring.");
  }
  if (/injection|hidden-instruction/.test(joined)) {
    add(-30, "Hidden instructions in text", "bad", "The posting text has unusual hidden characters or prompt-injection style wording.");
  }
  if (/scam-like/.test(joined)) {
    add(-22, "Scam-like wording", "bad", "The posting uses phrases often seen in recruitment scams (fees, wire transfers, etc.).");
  }
  if (/dmarc published/.test(joined)) add(8, "Email DMARC set", "ok", "The company domain publishes DMARC (helps stop spoofed email).");
  else if (/no dmarc/.test(joined)) add(-4, "No DMARC", "warn", "No DMARC record found for a contact domain — spoofing is easier.");
  if (/spf published/.test(joined)) add(5, "Email SPF set", "ok", "SPF is published for a contact domain.");
  if (/mx present/.test(joined)) add(5, "Receives email (MX)", "ok", "The domain can receive mail (MX records exist).");
  else if (/no mx/.test(joined)) add(-8, "No mail server (MX)", "warn", "A contact domain has no MX — unusual for a real employer inbox.");
  if (/free-mail contact/.test(joined)) {
    add(-10, "Free-mail contact", "warn", "Contact uses Gmail/Yahoo/etc. instead of a company domain — common in scams.");
  }

  if (/company name aligns/.test(joined)) {
    add(6, "Name matches website", "ok",
      company && host
        ? `“${company}” looks consistent with the apply-link host (${host}).`
        : "Company name looks consistent with the apply-link domain.");
  } else if (/mismatch/.test(joined)) {
    add(-12, "Name vs website look different", "bad",
      company && host
        ? `“${company}” does not look like the apply-link host (${host}). Often this is just a third-party job board — check that the real employer domain also appears in contacts.`
        : "The company name and apply-link domain do not look related. Sometimes that is a job board; sometimes it is a red flag.");
  }
  if (/unusual tld/.test(joined)) {
    add(-10, "Unusual website ending", "warn", "The apply host uses an uncommon top-level domain (.xyz, .top, …).");
  }

  score = Math.max(0, Math.min(100, score));
  const order = { bad: 0, warn: 1, ok: 2 };
  pills.sort((a, b) => order[a.level] - order[b.level]);
  const grade = score >= 75 ? "solid" : score >= 50 ? "mixed" : "risky";
  const summary = grade === "solid" ? "Looks clean for a public posting link."
    : grade === "mixed" ? "Some caution items — read the notes below."
      : "Several risk signals — verify the employer out-of-band before engaging.";
  return { score, grade, pills, summary };
}

/**
 * Score one job against the visitor's tailoring.
 * `p`   = { domains, level, region, minPay, nearMe, values: {dimensionKey: "seek" | "avoid"} }
 * `ctx` = session state: { unbans, unbanWeight(key), geo, dims } where dims is shared/values.json's dimensions.
 */
export function scoreJob(job, p, ctx) {
  const cyber = cyberProfile(job);
  const trust = job.trust?.score ?? 50;
  const stances = p.values || {};
  // Live re-analysis so Values Seek/Avoid changes are visible without rebuilding the catalog.
  const intelExtract = ctx.intel?.[job.ck]?.extract || "";
  const valuesMap = valuesForJob(job, ctx.dims, intelExtract, ctx.bdsIndex);
  // Avoid hides only on strong opposed evidence — see values-match / ethics.py.
  const clashes = valueClashes(stances, valuesMap, ctx.dims);
  const unban = ctx.unbans[job.id];

  const interest = interestMeter(job, p.domains);
  const values = valuesMeter(valuesMap, stances, ctx.dims);
  const location = locationMeter(job, p, ctx);
  const level = levelMeter(job, p.level);
  const minPay = Number(p.minPay) || 0;
  const pay = payMeter(job, minPay);
  const whyChecklist = [
    { key: "interest", label: "Interest", status: interest.status, detail: interest.short || interest.why },
    { key: "values", label: "Values", status: values.status || (values.active ? "set" : "neutral"),
      detail: values.short || values.why },
    { key: "location", label: "Place", status: location.status, detail: location.short || location.why },
    { key: "level", label: "Level", status: level.status, detail: level.short || level.why },
    { key: "pay", label: "Pay", status: pay.status, detail: pay.short || pay.why },
  ];
  const why = whyChecklist.map((w) => w.detail);

  // Weighted average of the axes that apply (pay and values only once chosen), scaled so a perfect
  // match reaches 114 (capped at 99). Values weigh more once active so Seek/Avoid is obvious.
  const parts = [[0.26, interest.meter], [0.16, location.meter], [0.08, level.meter],
    [0.12, trust], [0.10, cyber.score], ...(minPay ? [[0.10, pay.meter]] : []),
    ...(values.active ? [[0.18, values.meter]] : [])];
  const wsum = parts.reduce((a, [w]) => a + w, 0);
  let score = 28 + 0.86 * (parts.reduce((a, [w, m]) => a + w * m, 0) / wsum);

  // Learned unban: the row is allowed back in, but its clashing value still weighs a little.
  if (clashes.length && unban) {
    const soft = Math.min(12, 4 + ctx.unbanWeight(clashes[0].key) * 2);
    score -= soft; why.push(`Included despite clashing with "${clashes[0].label}" (−${soft})`);
  }

  // Community reports demote trust. Applied, strongly-linked email evidence may add or subtract a
  // smaller bounded amount; unrelated/uncertain mail is never included server-side.
  const reports = job.report_count || 0;
  const mailTrust = Math.max(-15, Math.min(12, Number(job.reports?.mail_trust) || 0));
  let trustMeter = trust;
  if (reports) {
    const soft = Math.min(18, 4 * reports);
    score -= soft;
    trustMeter = Math.max(5, trust - Math.min(25, reports * 5));
    why.push(`Community reports (${reports}) (−${soft} fit)`);
  }
  if (mailTrust) {
    const fitDelta = Math.round(mailTrust / 2);
    score += fitDelta;
    trustMeter = Math.max(5, Math.min(99, trustMeter + mailTrust));
    why.push(`Verified community email evidence (${mailTrust > 0 ? "+" : ""}${mailTrust} trust)`);
  }

  return {
    excluded: clashes.length > 0 && !unban,
    excludedBy: clashes.map((d) => d.label).join(", "),
    excludedKey: clashes[0]?.key ?? null,
    level: level.level,
    score: Math.max(0, Math.min(99, Math.round(score))),
    meters: { interest: interest.meter, values: values.meter, location: location.meter, level: level.meter,
      pay: pay.meter, trust: trustMeter, cyber: cyber.score },
    why,
    whyChecklist,
    valuesActive: values.active,
    cyber,
    valuesEvidence: valuesMap,
  };
}
