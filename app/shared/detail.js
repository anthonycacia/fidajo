/**
 * Detail-panel blocks used by both boards: values evidence + employer blurb, and the
 * "why this match" block (radar, per-axis bars, ranking reasons, cyber hygiene).
 * Pure string rendering, public-safe fields only.
 */
import { AXES, axisIdle, shapeMeters } from "./score.js";
import { radarSvg } from "./radar.js";
import { esc, tone } from "./lib.js";

const WIKI = "https://en.wikipedia.org/wiki/";

/** Prefer weapons / BDS evidence first so hard ethics hits are obvious. */
function sortValueKeys(keys, dims) {
  const priority = { bds: 0, weapons: 1, environment: 2, privacy: 3, finance: 4, harm: 5, labor: 6 };
  return [...keys].sort((a, b) => (priority[a] ?? 50) - (priority[b] ?? 50)
    || String(dims.find((d) => d.key === a)?.label || a)
      .localeCompare(String(dims.find((d) => d.key === b)?.label || b)));
}

/**
 * @param {object} r   scoreJob() result
 * @param {object} job
 * @param {{ prefs?: object }} [opts]
 */
export function shapeHtml(r, job, opts = {}) {
  const trust = job.trust || { score: 50, label: "unknown", contacts: {} };
  const contacts = [...(trust.contacts?.emails || []), ...(trust.contacts?.domains || [])];
  const prefs = opts.prefs || {};
  const checklist = r.whyChecklist || [];
  // Unset Tailor axes → 0 on bars + radar (vertex at center), matching the grey “Not set” copy.
  const meters = shapeMeters(r.meters, prefs);

  const axes = AXES.map((a) => {
    const idle = axisIdle(a.key, prefs);
    const v = Math.round(meters[a.key] ?? 0);
    return `<li class="axis ${tone(idle ? 0 : v)}${idle ? " is-idle" : ""}"><div class="axis-top"><b>${a.label}</b>
      <span class="axis-bar"><i style="width:${v}%"></i></span><em>${idle ? "—" : v}</em></div>
      <p>${esc(idle ? "Not set in Tailor — not counting toward Fit." : a.help)}</p></li>`;
  }).join("");

  const whyRows = checklist.length
    ? checklist.map((w) => {
      const idle = axisIdle(w.key, prefs) || w.status === "neutral";
      const mark = idle ? "–"
        : w.status === "ok" || w.status === "set" ? "✓"
          : w.status === "weak" ? "!"
            : "–";
      const cls = idle ? "idle"
        : w.status === "ok" || w.status === "set" ? "ok"
          : w.status === "weak" ? "weak" : "idle";
      return `<li class="why-check ${cls}"><span class="why-mark" aria-hidden="true">${mark}</span>
        <span class="why-body"><b>${esc(w.label)}</b><small>${esc(w.detail)}</small></span></li>`;
    }).join("")
    : (r.why || []).map((w) => `<li class="why-check idle"><span class="why-mark">–</span>
        <span class="why-body"><small>${esc(w)}</small></span></li>`).join("");

  const pills = (r.cyber?.pills || []).map((p) =>
    `<li class="cyber-item ${esc(p.level)}">
      <span class="cyber-pill ${esc(p.level)}">${esc(p.label)}</span>
      ${p.explain ? `<small>${esc(p.explain)}</small>` : ""}
    </li>`).join("");

  return `<div class="shape">
    <div class="shape-radar">${radarSvg(meters, {
      tone: tone(r.score), big: true,
    })}</div>
    <ul class="axes">${axes}</ul>
    <h4 class="shape-h">Why it ranked here</h4>
    <ul class="why-checks" role="list">${whyRows}</ul>
    <h4 class="shape-h">Cyber hygiene</h4>
    <p class="fine cyber-summary"><span class="cyber-score ${esc(r.cyber.grade)}">cyber ${r.cyber.score}</span>
      ${esc(r.cyber.summary || "")}</p>
    <ul class="cyber-list">${pills}</ul>
    <p class="fine">Trust ${trust.score}/100 · ${esc(trust.label)}${contacts.length
      ? ` · contact: ${contacts.slice(0, 3).map(esc).join(", ")}` : ""}</p>
  </div>`;
}

/**
 * @param {object} job
 * @param {object|null} about
 * @param {object} stances
 * @param {object[]} dims
 * @param {Record<string, [number, string[], string[]]>} [evidence]
 */
export function valuesHtml(job, about, stances, dims, evidence) {
  const vals = evidence || job.values || {};
  const keys = sortValueKeys(Object.keys(vals), dims);
  const rows = keys.map((key) => {
    const d = dims.find((x) => x.key === key);
    if (!d) return "";
    const [score, pos, neg] = vals[key];
    const stance = stances[key] === "seek" || stances[key] === "avoid" ? stances[key] : "";
    const idle = !stance;
    const stanceWord = stance === "seek" ? "lift" : stance === "avoid" ? "hide" : "";
    const tag = stanceWord
      ? `<i class="stance">you ${esc(stanceWord)}</i>`
      : `<i class="stance idle">off</i>`;
    const evidenceBits = [...pos.map((p) => `+ ${p}`), ...neg.map((n) => `− ${n}`)].join(" · ");
    return `<li class="val ${score > 0 ? "pos" : score < 0 ? "neg" : "mixed"}${idle ? " is-idle" : ""}">
      <b>${esc(d.label)}</b><em>${score > 0 ? "+" : ""}${score}</em>${tag}
      <span>${esc(evidenceBits)}</span></li>`;
  }).filter(Boolean);

  const link = about?.url?.startsWith(WIKI)
    ? ` <a href="${esc(about.url)}" target="_blank" rel="noopener noreferrer">Wikipedia</a> (CC BY-SA)` : "";
  return `<h4 class="shape-h">Values evidence</h4>
    <p class="fine">Signals from the employer name, Wikipedia blurb, and posting — not a moral verdict. Grey rows are dimensions still set to Off.</p>
    ${rows.length ? `<ul class="vals">${rows.join("")}</ul>`
      : `<p class="fine">No values signals found for this employer yet.</p>`}
    ${about ? `<details class="about"><summary>${esc(about.title)} — ${esc(about.description || "employer")}</summary>
      <p>${esc(about.extract)}${link}</p></details>` : ""}`;
}

/** Match-shape axis key for the Values tab. */
export function shapeKeyHtml() {
  return `<h4 class="shape-h">Match shape key</h4>
    <p class="axis-key">${AXES.map((a) => `<span class="key" title="${esc(a.help)}"><b>${a.label}</b> ${a.short}</span>`).join("")}</p>`;
}
