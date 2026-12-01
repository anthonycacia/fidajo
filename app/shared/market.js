/**
 * Market map — find where there is *space* (room) vs saturation (crowding).
 *
 * Space favors clusters with more open postings relative to seeker attention
 * (views + weighted applies from activity logs), then subtracts scam-report drag.
 * Overview: role clusters as a compact chart. Bar height = space.
 * Drill-in: employer columns on the same chart + optional ranked rows.
 */
import { DOMAINS } from "./domains.js";
import { esc } from "./lib.js";

const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
const DOMAIN_LABEL = Object.fromEntries(DOMAINS.map((d) => [d.key, d.label]));
const DRILL_OPEN = 8; // most-room employers to list
const DRILL_CROWDED = 3; // optional crowded callouts
const CHART_MAX_COLS = 12; // keep drill charts readable (swipe for the rest on narrow screens)

/**
 * Space = room left given inventory vs seeker heat.
 * Using postings-per-attention (not raw views) so large busy domains do not all
 * flatten to the same mid bar when traffic scales with job count.
 */
function finalize(buckets, { sort = "space" } = {}) {
  const list = Object.values(buckets).filter((c) => c.jobs > 0);
  if (!list.length) return [];
  const roomOf = (c) => c.jobs / (1 + c.views + 3 * c.applies);
  const maxRoom = Math.max(1e-6, ...list.map(roomOf));
  const maxJobs = Math.max(1, ...list.map((c) => c.jobs));
  const rows = list.map((c) => {
    const heat = c.views + 3 * c.applies;
    const room = roomOf(c) / maxRoom; // 0–1 relative room
    const inventory = c.jobs / maxJobs; // keep a little weight on absolute openings
    const scamDrag = clamp(c.scam / Math.max(1, c.jobs), 0, 1);
    const space = clamp(
      Math.round(100 * (0.70 * room + 0.20 * inventory + 0.10 * (1 - scamDrag))),
      0, 100,
    );
    const maxHeat = Math.max(1, ...list.map((x) => x.views + 3 * x.applies));
    return {
      key: c.key,
      label: c.label,
      jobs: c.jobs,
      views: c.views,
      applies: c.applies,
      reportTotal: c.reports,
      density: Math.round(100 * inventory),
      pressure: Math.round(100 * (heat / maxHeat)),
      scamDrag: Math.round(100 * scamDrag),
      saturation: 100 - space,
      space,
    };
  });
  if (sort === "space") rows.sort((a, b) => b.space - a.space || a.label.localeCompare(b.label));
  else rows.sort((a, b) => a.label.localeCompare(b.label));
  return rows;
}

/** Tone for space score: open / mid / tight. */
function spaceTone(space) {
  if (space >= 60) return "open";
  if (space >= 35) return "mid";
  return "tight";
}

/**
 * Top-level clusters by interest domain (sorted most space first).
 * @param {object[]} jobs
 * @param {{pressure?: Record<string, {views?: number, applies?: number}>}} [opts]
 */
export function marketClusters(jobs, opts = {}) {
  const pressure = opts.pressure || {};
  const byKey = Object.fromEntries(DOMAINS.map((d) => [d.key, {
    key: d.key, label: d.label, jobs: 0, views: 0, applies: 0, reports: 0, scam: 0,
  }]));

  for (const job of jobs || []) {
    // Untagged postings (no Interest domain) land in _other — still browsable.
    const domains = job.domains?.length ? job.domains : ["_other"];
    const reps = Number(job.report_count) || 0;
    const scam = Number(job.reports?.by_reason?.scam) || 0;
    for (const key of domains) {
      const bucket = byKey[key] || (byKey[key] = {
        key,
        label: key === "_other" ? "Untagged roles" : (DOMAIN_LABEL[key] || key),
        jobs: 0, views: 0, applies: 0, reports: 0, scam: 0,
      });
      bucket.jobs += 1;
      bucket.reports += reps;
      bucket.scam += scam;
    }
  }

  for (const [key, p] of Object.entries(pressure)) {
    if (!byKey[key]) continue;
    byKey[key].views += Number(p.views) || 0;
    byKey[key].applies += Number(p.applies) || 0;
  }

  return finalize(byKey);
}

/**
 * Drill-in: companies inside one domain (space-sorted).
 * @param {object[]} jobs
 * @param {string} domainKey
 * @param {{pressure?: Record<string, {views?: number, applies?: number}>, companyPressure?: Record<string, {views?: number, applies?: number}>}} [opts]
 */
export function marketSubclusters(jobs, domainKey, opts = {}) {
  const companyPressure = opts.companyPressure || {};
  const byCo = {};
  const inDomain = (jobs || []).filter((j) => {
    const tags = j.domains || [];
    return domainKey === "_other" ? tags.length === 0 : tags.includes(domainKey);
  });

  for (const job of inDomain) {
    const label = (job.company || "Unknown").trim() || "Unknown";
    const key = label.toLowerCase();
    const bucket = byCo[key] || (byCo[key] = {
      key, label, jobs: 0, views: 0, applies: 0, reports: 0, scam: 0,
    });
    bucket.jobs += 1;
    bucket.reports += Number(job.report_count) || 0;
    bucket.scam += Number(job.reports?.by_reason?.scam) || 0;
  }

  // Real per-company seeker heat when available (not domain heat split by headcount).
  for (const [key, bucket] of Object.entries(byCo)) {
    const p = companyPressure[key];
    if (!p) continue;
    bucket.views += Number(p.views) || 0;
    bucket.applies += Number(p.applies) || 0;
  }

  return finalize(byCo);
}

function chartSlice(clusters, selectedKey, leaf) {
  const shown = clusters.slice(0, CHART_MAX_COLS);
  if (selectedKey && leaf && !shown.some((c) => c.key === selectedKey)) {
    const picked = clusters.find((c) => c.key === selectedKey);
    if (picked) shown[shown.length - 1] = picked;
  }
  return shown;
}

/** Prefer a natural break so labels can wrap to two lines. */
function twoLineLabel(label, leaf) {
  const raw = String(label || "").trim();
  if (!raw) return "";
  if (!leaf && raw.includes("&")) return raw.replace(/\s*&\s*/, " &\n");
  if (raw.length <= 14) return raw;
  const parts = raw.split(/[\s/]+/);
  if (parts.length < 2) return raw.length > 22 ? `${raw.slice(0, 20)}…` : raw;
  const mid = Math.ceil(parts.length / 2);
  return `${parts.slice(0, mid).join(" ")}\n${parts.slice(mid).join(" ")}`;
}

/**
 * Column chart with HTML labels under bars (rotated SVG text was unreadable on PC).
 * @param {object[]} clusters
 * @param {string|null} selectedKey
 * @param {{ mode?: "domain" | "employer", aria?: string }} [opts]
 */
function spaceChartBlock(clusters, selectedKey, opts = {}) {
  const mode = opts.mode || "domain";
  const leaf = mode === "employer";
  const shown = chartSlice(clusters, selectedKey, leaf);
  const n = shown.length || 1;
  const colPitch = leaf ? 88 : 80;
  const W = Math.max(360, n * colPitch + 40);
  const H = 118;
  const pad = { t: 20, r: 8, b: 8, l: 30 };
  const innerW = W - pad.l - pad.r;
  const innerH = H - pad.t - pad.b;
  const gap = 8;
  const colW = Math.max(26, innerW / n);
  const barW = Math.max(14, colW - gap);
  const minBar = 14; // tiny rects disappear on light backgrounds — always show a stub
  const fills = { open: "#1a9a7a", mid: "#c4a035", tight: "#c44b4b" };
  const dataAttr = leaf ? "data-market-leaf" : "data-market";
  const labelAttr = leaf ? "data-market-leaf-label" : "";

  const cols = shown.map((c, i) => {
    const x0 = pad.l + i * colW;
    const x = x0 + (colW - barW) / 2;
    const h = minBar + (Math.max(0, c.space) / 100) * (innerH - minBar);
    const y = pad.t + innerH - h;
    const on = c.key === selectedKey;
    const tone = spaceTone(c.space);
    const title = leaf
      ? `${c.label}: ${c.space} space · ${c.jobs} posting${c.jobs === 1 ? "" : "s"} — tap to focus`
      : `${c.label}: ${c.space} space (saturation ${c.saturation}) · ${c.jobs} posting${c.jobs === 1 ? "" : "s"} — tap to open`;
    const lx = x0 + colW / 2;
    const extra = leaf ? ` ${labelAttr}="${esc(c.label)}"` : "";
    return `<g class="market-col tone-${tone}${on ? " on" : ""}" ${dataAttr}="${esc(c.key)}"${extra} role="button"
        tabindex="0" aria-pressed="${on ? "true" : "false"}" aria-label="${esc(title)}">
      <title>${esc(title)}</title>
      <rect class="market-hit" x="${x0}" y="${pad.t}" width="${colW}" height="${innerH}"></rect>
      <rect class="market-bar" x="${x}" y="${y}" width="${barW}" height="${h}" rx="4"
        fill="${fills[tone]}" stroke="rgba(7,17,26,0.14)" stroke-width="1"></rect>
      <text class="market-sat" x="${lx}" y="${y - 5}" text-anchor="middle">${c.space}</text>
    </g>`;
  }).join("");

  const labels = shown.map((c) => {
    const on = c.key === selectedKey;
    const tone = spaceTone(c.space);
    const title = `${c.label} · ${c.space} space · ${c.jobs} jobs`;
    const extra = leaf ? ` data-market-leaf-label="${esc(c.label)}"` : "";
    return `<button type="button" class="market-col-lab tone-${tone}${on ? " on" : ""}"
      ${dataAttr}="${esc(c.key)}"${extra} title="${esc(title)}" aria-pressed="${on ? "true" : "false"}">
      <span>${esc(twoLineLabel(c.label, leaf))}</span>
    </button>`;
  }).join("");

  const more = clusters.length > shown.length
    ? `<p class="fine market-hint">${clusters.length - shown.length} more — open <b>Roles &amp; employers</b> to browse all.</p>`
    : "";

  // Lock chart width to the SVG so HTML labels line up under bars (--market-cols).
  return `<div class="market-chart-block" style="max-width:${W}px">
    <div class="market-chart-scroll">
      <div class="market-chart" style="width:${W}px;--market-cols:${n};--market-pad-l:${pad.l}px">
        <svg class="market-svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}"
          role="img" aria-label="${esc(opts.aria || "Space by cluster")}">
          <text class="market-axis" x="2" y="${pad.t + 10}">room</text>
          <text class="market-axis" x="2" y="${pad.t + innerH}">full</text>
          ${cols}
        </svg>
        <div class="market-col-labs" role="group" aria-label="Column labels">${labels}</div>
      </div>
    </div>
  </div>${more}`;
}

/** Role / employer rows used when the board is in Roles & employers view. */
function rowsListHtml(clusters, selectedKey, { leaf = false, inlineHtml = "" } = {}) {
  if (!leaf) {
    return `<ul class="market-list">
      ${clusters.map((c) => {
        const on = c.key === selectedKey;
        const tone = spaceTone(c.space);
        return `<li>
          <button type="button" class="market-row tone-${tone}${on ? " on" : ""}" data-market="${esc(c.key)}"
            aria-pressed="${on ? "true" : "false"}">
            <span class="market-row-kind">${c.space >= 60 ? "Room" : c.space >= 35 ? "Mixed" : "Full"}</span>
            <span class="market-row-label">${esc(c.label)}</span>
            <span class="market-row-meta">${c.jobs} job${c.jobs === 1 ? "" : "s"}</span>
            <span class="market-row-space" title="Space (room) in this cluster">${c.space}<small>space</small></span>
            <span class="market-row-track" aria-hidden="true"><span style="width:${c.space}%"></span></span>
          </button>
        </li>`;
      }).join("")}
    </ul>`;
  }

  const open = clusters.slice(0, DRILL_OPEN);
  const crowded = [...clusters].sort((a, b) => b.saturation - a.saturation)
    .filter((c) => c.space < 40 && !open.some((o) => o.key === c.key))
    .slice(0, DRILL_CROWDED);

  const row = (c, kind) => {
    const on = c.key === selectedKey;
    const tone = spaceTone(c.space);
    const expand = on && inlineHtml
      ? `<div class="market-inline" id="marketInline">${inlineHtml}</div>`
      : "";
    return `<li class="${on ? "is-open" : ""}">
      <button type="button" class="market-row tone-${tone}${on ? " on" : ""}" data-market-leaf="${esc(c.key)}"
        data-market-leaf-label="${esc(c.label)}" aria-pressed="${on ? "true" : "false"}"
        aria-expanded="${on ? "true" : "false"}">
        <span class="market-row-kind">${kind}</span>
        <span class="market-row-label">${esc(c.label)}</span>
        <span class="market-row-meta">${c.jobs} posting${c.jobs === 1 ? "" : "s"}</span>
        <span class="market-row-space">${c.space}<small>space</small></span>
        <span class="market-row-track" aria-hidden="true"><span style="width:${c.space}%"></span></span>
      </button>
      ${expand}
    </li>`;
  };

  return `<div class="market-drill">
    <p class="market-drill-lead">Tap an employer to expand its jobs. Tap again to collapse.</p>
    <ul class="market-list">
      ${open.map((c) => row(c, c.space >= 60 ? "Room" : "Mixed")).join("")}
    </ul>
    ${crowded.length ? `<p class="market-drill-sub">Crowded here</p>
      <ul class="market-list market-list-crowded">
        ${crowded.map((c) => row(c, "Full")).join("")}
      </ul>` : ""}
    ${clusters.length > DRILL_OPEN
      ? `<p class="fine market-hint">${clusters.length - DRILL_OPEN} more employers — use search or Clear role filter to browse them.</p>`
      : ""}
  </div>`;
}

/**
 * Chart block — always visible above the list stage.
 */
export function marketChartHtml(opts) {
  const {
    clusters,
    level = "overview",
    domainKey = null,
    domainLabel = "",
    selectedKey = null,
  } = opts || {};

  if (!clusters.length) {
    return `<section class="market" aria-label="Market map">
      <p class="fine">No clusters yet — open jobs to populate the map.</p></section>`;
  }

  const drilled = level === "domain";
  const topSpace = clusters.slice(0, 3).map((c) => String(c.label).split("/")[0].trim()).join(", ");

  const here = domainLabel || (domainKey === "_other" ? "Untagged roles" : DOMAIN_LABEL[domainKey]) || domainKey || "";

  const body = drilled
    ? spaceChartBlock(clusters, selectedKey, {
      mode: "employer",
      aria: `Space by employer in ${domainLabel || "this role"} (taller = more room)`,
    })
    : spaceChartBlock(clusters, selectedKey, {
      mode: "domain",
      aria: "Space by role (taller = more room)",
    });

  return `<section class="market" data-market-level="${esc(level)}"${domainKey ? ` data-market-domain="${esc(domainKey)}"` : ""} aria-label="Market map — space vs saturation">
    <header class="market-head">
      <div class="market-head-text">
        <h2 class="market-title">${drilled ? "Employer space" : "Where there is space"}</h2>
        <p class="market-sub">${drilled
    ? `In ${esc(here)} — taller bars mean more room relative to seeker attention.`
    : `Taller = more room. Right now most room near: <b>${esc(topSpace || "—")}</b>.`}</p>
      </div>
    </header>
    ${drilled ? `<div class="market-chart-back">
      <button type="button" class="btn primary" data-market-back>← All roles</button>
      <span class="market-crumb-here">${esc(here)}</span>
    </div>` : ""}
    ${body}
  </section>`;
}

/** Roles & employers list (below the chart when that browse mode is selected). */
export function marketRowsHtml(opts) {
  const {
    clusters,
    level = "overview",
    selectedKey = null,
    inlineHtml = "",
  } = opts || {};
  if (!clusters.length) return "";
  const drilled = level === "domain";
  return rowsListHtml(clusters, selectedKey, { leaf: drilled, inlineHtml });
}
