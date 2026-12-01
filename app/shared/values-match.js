/**
 * Client-side values evidence — mirrors scripts/ethics.py so Seek/Avoid updates
 * re-rank immediately from company + title + blurb (+ intel), without waiting on a catalog rebuild.
 * BDS company matching uses shared/bds-targets.json (name-only).
 */

/** Strong opposed evidence (name / list hit) — Avoid hides at this level. */
export const AVOID_AT = -40;

const JD_CHARS = 20_000;
const MAX_EVIDENCE = 6;
const NAME_W = 3;
const INTEL_W = 2;
const BODY_CAP = 1;

export function normValuesText(text) {
  return String(text || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
}

function phraseHits(phrases, text) {
  if (!phrases?.length || !text) return [];
  const hits = [];
  for (const raw of phrases) {
    const p = normValuesText(raw);
    if (!p) continue;
    // Word-boundary-ish: spaces around the normalized phrase (text is already spaced).
    if (` ${text} `.includes(` ${p} `) || text === p) hits.push(p);
  }
  return hits;
}

function scoreFromNet(net) {
  if (!net) return 0;
  return Math.round((100 * net) / (Math.abs(net) + 2));
}

/** Build a fast lookup from bds-targets.json. */
export function buildBdsIndex(targetsDoc) {
  const pairs = [];
  for (const t of targetsDoc?.targets || []) {
    const label = String(t.name || "").trim();
    if (!label) continue;
    for (const n of [label, ...(t.aliases || [])]) {
      const nn = normValuesText(n);
      if (nn) pairs.push([nn, label]);
    }
  }
  pairs.sort((a, b) => b[0].length - a[0].length);
  const signals = (targetsDoc?.israelSignals || []).map(normValuesText).filter(Boolean);
  return { pairs, signals };
}

export function matchBdsCompany(company, index) {
  const hay = ` ${normValuesText(company)} `;
  if (!hay.trim() || !index?.pairs?.length) return null;
  for (const [alias, label] of index.pairs) {
    if (hay.includes(` ${alias} `) || hay.trim() === alias) return label;
  }
  return null;
}

/**
 * Israel HQ / .il style signals from location, city, country, company name, or intel.
 * Used by Avoid(BDS) and city-filter cleanup so catalog lag can't leave Tel Aviv visible.
 * Also treats country code IL / "Israel" as a hard hit (ISO IL ≠ Illinois once catalog-tagged).
 */
export function matchIsraelSignals(job, index, intelExtract = "") {
  const hits = [];
  const seen = new Set();
  const push = (s) => {
    if (!s || seen.has(s)) return;
    seen.add(s);
    hits.push(s);
  };

  // Country field from parse_location — catches rows whose city label alone is ambiguous.
  const country = normValuesText(job?.country || "");
  if (country === "il" || country === "israel") push("israel");

  if (!index?.signals?.length) return hits;
  const hay = normValuesText(
    `${job?.location || ""} ${job?.city || ""} ${job?.company || ""} ${intelExtract || ""}`
  );
  if (!hay) return hits;
  for (const s of index.signals) {
    if (` ${hay} `.includes(` ${s} `) || hay === s) push(s);
  }
  return hits;
}

/** True when a city-filter label itself is an Israel place (drop even if a row slipped past). */
export function isIsraelCityLabel(city, index) {
  if (!city || city === "Remote") return false;
  return matchIsraelSignals({ city, location: city }, index).length > 0;
}

/**
 * @param {object} job
 * @param {object[]} dims  values.json dimensions (with pos/neg arrays)
 * @param {string} [intelExtract]
 * @param {{ pairs: [string,string][], signals: string[] }} [bdsIndex]
 * @returns {Record<string, [number, string[], string[]]>}
 */
export function analyzeValues(job, dims, intelExtract = "", bdsIndex = null) {
  const nameText = normValuesText(`${job.company || ""} ${job.title || ""}`);
  const intelText = normValuesText(intelExtract);
  const bodyText = normValuesText(String(job.blurb || "").slice(0, JD_CHARS));
  const locText = normValuesText(job.location || "");
  const sources = [
    [NAME_W, null, nameText],
    [INTEL_W, null, intelText],
    [1, BODY_CAP, bodyText],
  ];
  const out = {};

  for (const d of dims || []) {
    let net = 0;
    const posSeen = new Set();
    const negSeen = new Set();
    for (const [weight, cap, text] of sources) {
      const pos = phraseHits(d.pos, text);
      const neg = phraseHits(d.neg, text);
      let diff = pos.length - neg.length;
      if (cap != null) diff = Math.max(-cap, Math.min(cap, diff));
      net += weight * diff;
      pos.forEach((p) => posSeen.add(p));
      neg.forEach((n) => negSeen.add(n));
    }
    if (posSeen.size || negSeen.size) {
      out[d.key] = [
        scoreFromNet(net),
        [...posSeen].sort().slice(0, MAX_EVIDENCE),
        [...negSeen].sort().slice(0, MAX_EVIDENCE),
      ];
    }
  }

  if (bdsIndex) {
    const label = matchBdsCompany(job.company, bdsIndex);
    // Include city field — some catalog rows split location into city/country.
    const israelBits = matchIsraelSignals(
      { location: locText, city: job.city, company: nameText },
      bdsIndex,
      intelText,
    );
    if (label || israelBits.length) {
      const prev = out.bds || [0, [], []];
      let score = prev[0];
      const neg = new Set(prev[2]);
      if (label) {
        neg.add(label.toLowerCase());
        score = Math.min(score, -60);
      }
      // Company-list hits and Israel signals stack — both belong under BDS Avoid.
      israelBits.forEach((b) => neg.add(b));
      if (!label && israelBits.length) score = Math.min(score, -50);
      out.bds = [score, prev[1].slice(0, MAX_EVIDENCE), [...neg].sort().slice(0, MAX_EVIDENCE)];
    }
  }

  return out;
}

/**
 * Merge live analysis over catalog values (live wins on conflict so the filter feels responsive).
 */
export function valuesForJob(job, dims, intelExtract, bdsIndex) {
  const live = analyzeValues(job, dims, intelExtract, bdsIndex);
  const base = job.values && typeof job.values === "object" ? { ...job.values } : {};
  return { ...base, ...live };
}

/** Clash dimensions for Hide (UI) / avoid (prefs): strong opposed evidence only. */
export function valueClashes(stances, values, dims) {
  return (dims || []).filter((d) => {
    const score = values?.[d.key]?.[0] ?? 0;
    return stances[d.key] === "avoid" && score <= AVOID_AT;
  });
}
