/**
 * The job board shared by the private app and the public demo: one "Refine your list" card
 * (tailor + Values + Search/Place/List filters), table and the Job | Resume side panel. It
 * scores, filters and renders in memory only. Loading data, persistence and everything private
 * (documents, downloads, AI rationale) belong to the app's adapter. This file never names a
 * private field. Recruiter-email attach may POST a domain string via mailcheck.js (never a body).
 *
 * Adapter, supplied by each app:
 *   jobs        public-shaped jobs, `id` a string (scripts/demo_catalog.py row_to_demo_job)
 *   intel       employer blurbs keyed by job.ck
 *   seed        default tailoring {domains, level, minPay, region, values, sort}; Reset returns here
 *   prefix      localStorage prefix for this app's tailoring and learned unbans
 *   marks       {get(id) -> status | undefined, set(id, status | null) -> void | Promise}
 *   seen        {has(id) -> boolean, add(id)}
 *   note, autoSelect (default true), notify(msg), onSelect(job)             all optional
 *   detail      (job) -> Promise, optional lazy per-job fetch handed to the hooks below
 *   extras      optional {
 *     resumeLabel (html), resumePane(el, {job, detail, prefs}),   the second tab
 *     jobExtras(job, detail, scoreRow) -> html,                     extra blocks in the Job tab
 *     columns: [{key, label, cell(job) -> html}],
 *     filters: [{id, label, options: [[value, text]], value (default), test(job, value)}],
 *     sorts: {key: {label, cmp(a, b)}}                              rows are {job, score, meters, ...}
 *   }
 *   onBdsAttempt optional (tried: "off" | "prefer") — locked BDS control was clicked
 *   report      optional (job, reason) -> void | Promise; enables the Report control in the Job pane
 *   flaggedDomains optional {domain: {total, confirmed, expected_company[]}} from shared auto/community flags
 *   hasReported optional (id) -> boolean; hides Report after this browser already voted
 *   mailCheckUrl optional DNS endpoint (default "/api/public/mail-check"); domain string only, never a body
 *   shareMailEvidence optional (job, evidence) -> Promise; sends only bounded summary, never message/header text
 *   retractMailEvidence optional (job, evidence) -> Promise; reverses that browser's shared evidence
 *   marks.get   may return a status string or {status, at} (ISO) so Applied can show follow-up age
 */
import { AXES, LEVELS, PAY_STEPS, PLACE_LABELS, formatPay, payKey, payUsd, scoreJob, shapeMeters, usdHint } from "./score.js";
import { DOMAINS } from "./domains.js";
import { detectGeo, geoLabel } from "./geo.js";
import { shapeHtml, shapeKeyHtml, valuesHtml } from "./detail.js";
import { buildBdsIndex, isIsraelCityLabel, matchBdsCompany, matchIsraelSignals, valueClashes } from "./values-match.js";
import { radarSvg } from "./radar.js";
import { MARKS, ageDays, ageLabel, debounce, esc, isNewToday, loadJson, safeUrl, saveJson, tone, triageHtml } from "./lib.js";
import { analyzeMail, domainSquat, mailHtml } from "./mailcheck.js";
import { marketChartHtml, marketRowsHtml, marketClusters, marketSubclusters } from "./market.js";

/* ---------- static configuration ---------- */

const BASE_SORTS = {
  fit: { label: "Best match", cmp: (a, b) => b.score - a.score },
  new: { label: "Newest first", cmp: (a, b) => (b.job.first_seen || "").localeCompare(a.job.first_seen || "") || (b.score - a.score) },
  pay: { label: "Pay (high first)", cmp: (a, b) => payKey(b.job) - payKey(a.job) },
  location: { label: "Nearest / place", cmp: (a, b) => (b.meters.location - a.meters.location) || (b.score - a.score) },
  trust: { label: "Trust", cmp: (a, b) => b.meters.trust - a.meters.trust },
  cyber: { label: "Cyber hygiene", cmp: (a, b) => b.meters.cyber - a.meters.cyber },
};
const ADDED = [["", "Added: any time"], ["0", "Today"], ["3", "Last 3 days"], ["7", "Last 7 days"], ["30", "Last 30 days"]];
const WORK = [["", "Any work style"], ["remote", "Remote"], ["hybrid", "Hybrid"], ["onsite", "On-site"]];
// "Remote or Hybrid" = remote location but the posting says hybrid (usually a hybrid role), so it only counts as Hybrid.
const WORK_TEST = { remote: (m) => m === "Remote", hybrid: (m) => /Hybrid/.test(m), onsite: (m) => m === "On-site" };
const SEEN = [["", "Seen: any"], ["unseen", "Not opened yet"], ["seen", "Opened"]];
const TRUST = [["0", "Any trust"], ["50", "Trust 50+"], ["75", "Trust 75+"]];
const MINE = [["", "My list: hide blocked"], ["applied", "Applied"], ["applied_stale", "Applied · follow up (7d+)"],
  ["interested", "Saved for review"], ["not_interested", "Blocked"], ["unmarked", "Unmarked"], ["everything", "Everything"]];

const MAX_DOMAINS = 5;

/** Top refine row: short selects / multi. Values sits full-width below; Region + Near me are Place. */
const TAILOR = [
  { key: "domains", label: "Interests", hint: "topics to rank up", type: "multi",
    help: `Pick up to ${MAX_DOMAINS} areas you'd enjoy. Matching jobs move up; use Only show interest matches near the list to hide the rest.`,
    options: DOMAINS.map((d) => [d.key, d.label]) },
  { key: "level", label: "Experience", hint: "your seniority", type: "single", options: LEVELS,
    help: "Seniority is read from the job title. Jobs far from your level rank lower." },
  { key: "minPay", label: "Min pay", hint: "lowest base pay (USD)", type: "single", options: PAY_STEPS,
    help: "Jobs whose posted pay that matches rank higher; jobs paying less are hidden. Postings without pay stay, unless 'Pay listed' filter is on." },
];
const VALUES_CTL = {
  key: "values", label: "Values", hint: "lift allies / hide opposed", type: "values",
  help: "Each theme names the good you care about. Lift raises matching employers. Hide removes the opposed side (and also raises matches).",
};

const FILTER_FIELDS = ["q", "sort", "city", "region", "work", "added", "mine", "paid", "excl"];
const MORE_FILTERS = ["seen", "source", "trust"]; // tucked under "More" so the default row stays one line-ish
const REASON_LABEL = {
  broken: "Broken link", expired: "Expired / filled", scam: "Scam / ghost",
  typosquat: "Typosquat domain", other: "Other",
};

const options = (pairs) => pairs.map(([v, t]) => `<option value="${esc(v)}">${esc(t)}</option>`).join("");
const shortDate = (iso) => new Date(`${iso.slice(0, 10)}T00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" });

/**
 * Render the board into `root` and wire it up. Resolves once mounted.
 * @returns {{select(id), getPrefs(), getGeo(), unbanCount()}}
 */
export async function mountBoard(root, adapter) {
  // Parallel JSON loads — shaves a round-trip off Browse first paint.
  const [valuesPayload, bdsPayload] = await Promise.all([
    fetch(new URL("./values.json", import.meta.url)).then((r) => r.json()),
    fetch(new URL("./bds-targets.json", import.meta.url)).then((r) => r.json()),
  ]);
  const dims = valuesPayload.dimensions;
  const bdsIndex = buildBdsIndex(bdsPayload);
  const extras = adapter.extras || {};
  const columns = extras.columns || [];
  const extraFilters = extras.filters || [];
  const sorts = { ...BASE_SORTS, ...(extras.sorts || {}) };
  const jobs = adapter.jobs;
  const flaggedDomains = { ...(adapter.flaggedDomains || {}) };
  const $ = (sel) => root.querySelector(sel);
  const jobById = (id) => jobs.find((j) => j.id === id) || null;

  // Progressive Fit scoring: paint ~3 pages first, finish the rest in idle chunks.
  const SCORE_PRIME = 120; // pageSize (40) × 3
  const SCORE_CHUNK = 50;
  const scoreCache = new Map(); // `${jobId}\0${prefsKey}` -> scoreJob result
  let scorePrefsKey = "";
  let scoreToken = 0;
  let scoreTimer = 0;
  const levelLabel = (k) => LEVELS.find(([v]) => v === k)?.[1];
  const workLabel = (j) => (j.work_mode && j.work_mode !== "Unclear" ? j.work_mode : "");
  /** Normalize marks.get → {status, at}; older demo storage was a bare status string. */
  const markInfo = (id) => {
    const m = adapter.marks.get(id);
    if (!m) return {};
    return typeof m === "string" ? { status: m } : { status: m.status, at: m.at };
  };
  const markStatus = (id) => markInfo(id).status;
  const markAgeDays = (id) => {
    const at = markInfo(id).at;
    if (!at) return null;
    const t = Date.parse(at);
    return Number.isNaN(t) ? null : Math.max(0, Math.round((Date.now() - t) / 86400000));
  };

  const KEY = {
    // v4: default BDS Avoid (support boycott)
    tailor: `${adapter.prefix}_tailor_v4`,
    unbans: `${adapter.prefix}_unbans_v1`,
    mail: `${adapter.prefix}_mail_v1`, // job id -> header summary (no body)
    listView: `${adapter.prefix}_list_view_v1`, // "jobs" | "rows"
  };
  // BDS Avoid is the default if you support the boycott; other dims start Ignore.
  const seed = {
    domains: [], onlyMatches: false, level: "", minPay: "", region: "",
    sort: "fit",
    ...adapter.seed,
    values: { bds: "avoid", ...(adapter.seed?.values || {}) },
  };
  const mailCheckUrl = adapter.mailCheckUrl || "/api/public/mail-check";
  const mailIntelUrl = adapter.mailIntelUrl || "/api/public/mail-intel";

  /** Saved tailoring, validated: storage is user-editable, so unknown keys and values are dropped. */
  function restore(saved = {}) {
    const p = { ...seed, values: { ...seed.values } };
    if (Array.isArray(saved.domains)) p.domains = saved.domains.filter((d) => DOMAINS.some((x) => x.key === d)).slice(0, MAX_DOMAINS);
    for (const t of TAILOR) { // single-choice answers must be "Any" or one of the offered options
      if (t.type === "single" && (saved[t.key] === "" || t.options.some(([v]) => String(v) === saved[t.key]))) p[t.key] = saved[t.key];
    }
    // Region lives in the filter row now but is still part of saved tailoring / Fit scoring.
    if (saved.region === "" || Object.hasOwn(PLACE_LABELS, saved.region)) p.region = saved.region ?? p.region;
    if (typeof saved.onlyMatches === "boolean") p.onlyMatches = saved.onlyMatches;
    if (saved.values && typeof saved.values === "object") {
      p.values = {};
      for (const d of dims) {
        const v = saved.values[d.key];
        if (v === "seek" || v === "avoid") p.values[d.key] = v;
        else if (Object.hasOwn(saved.values, d.key)) continue; // explicit ignore
        else if (seed.values[d.key]) p.values[d.key] = seed.values[d.key]; // untouched → seed default
      }
    }
    // Public demo: BDS stance is fixed to Avoid (Ignore/Seek controls are disabled in the UI).
    p.values.bds = "avoid";
    if (Object.hasOwn(sorts, saved.sort)) p.sort = saved.sort; // own keys only: "constructor" must not pass
    return p;
  }

  const savedMail = loadJson(KEY.mail);
  // v1 stored one object per job; v2 keeps a dated, deduplicated timeline.
  for (const [id, value] of Object.entries(savedMail)) {
    const records = Array.isArray(value) ? value : value?.at ? [value] : [];
    savedMail[id] = records.map((e, i) => ({
      ...e,
      id: e.id || `legacy-${id}-${i}`,
      checks: e.checks || (e.flags || []).map((f) => ({ label: f, state: "warn", detail: "Legacy check" })),
      relation: Number.isFinite(e.relation) ? e.relation : 0,
      security: Number.isFinite(e.security) ? e.security : 0,
      recommendation: e.recommendation || "review",
      communityWeight: Number.isFinite(e.communityWeight) ? e.communityWeight : 0,
      shared: Boolean(e.shared),
    }));
  }
  const state = {
    prefs: { ...restore(loadJson(KEY.tailor)), nearMe: false }, // Near me is opt-in each visit (it sends your IP to a geo service)
    filters: {},
    x: {},
    selectedId: null,
    tab: "job",
    geo: null,
    geoMsg: "",
    unbans: loadJson(KEY.unbans),
    detail: new Map(), // job id -> fetched detail (null while in flight)
    mail: savedMail, // job id -> dated email evidence summaries (no body/full headers)
    mailOpenId: null,
    shownKey: "",
    marketDomain: null, // domain filter from chart (overview or drill-in)
    marketCompany: null, // company filter when drilled into a domain
    marketLevel: "overview", // "overview" | "domain"
    // One list at a time: job listings XOR roles/employers (chart always stays above).
    listView: loadJson(KEY.listView)?.view === "rows" ? "rows" : "jobs",
    page: 0,
    pageSize: 40,
    pinSelect: false, // explicit row/market pick — don't let autoSelect steal it
    scorePending: 0, // listings still waiting on Fit scores
  };

  const unbanWeight = (key) => Object.values(state.unbans).filter((u) => u.category === key).length;
  const saveTailor = () => {
    const { nearMe, ...keep } = state.prefs;
    keep.values = { ...(keep.values || {}), bds: "avoid" };
    saveJson(KEY.tailor, keep);
  };

  /** Fingerprint of everything that changes Fit so the score cache can invalidate. */
  function prefsScoreKey() {
    const p = state.prefs;
    return JSON.stringify({
      d: p.domains, o: p.onlyMatches, l: p.level, pay: p.minPay, r: p.region,
      n: p.nearMe, v: p.values, g: state.geo && [state.geo.city, state.geo.code],
      u: Object.keys(state.unbans).sort(),
    });
  }

  function syncScoreCacheKey() {
    const key = prefsScoreKey();
    if (key !== scorePrefsKey) {
      scorePrefsKey = key;
      scoreCache.clear();
      scoreToken += 1;
    }
    return scorePrefsKey;
  }

  function cacheKey(jobId) {
    return `${jobId}\0${scorePrefsKey}`;
  }

  function scoreOne(job, ctx) {
    const k = cacheKey(job.id);
    let hit = scoreCache.get(k);
    if (hit) return hit;
    hit = scoreJob(job, state.prefs, ctx);
    scoreCache.set(k, hit);
    return hit;
  }

  /** Score up to `limit` yet-unscored jobs from `list` (mutation-safe via token). */
  function ensureScores(list, ctx, limit = Infinity) {
    const token = scoreToken;
    let n = 0;
    for (const job of list) {
      if (token !== scoreToken) break;
      if (scoreCache.has(cacheKey(job.id))) continue;
      scoreOne(job, ctx);
      n += 1;
      if (n >= limit) break;
    }
    return n;
  }

  /** Jobs that belong in the current chart domain drill (matches marketSubclusters). */
  function inMarketDomain(job) {
    if (!state.marketDomain) return true;
    const tags = job.domains || [];
    return state.marketDomain === "_other" ? tags.length === 0 : tags.includes(state.marketDomain);
  }

  function scheduleScoreRemainder(filtered) {
    const token = scoreToken;
    clearTimeout(scoreTimer);
    scoreTimer = setTimeout(() => {
      if (token !== scoreToken) return;
      const ctx = scoreCtx();
      const pending = filtered.filter((j) => !scoreCache.has(cacheKey(j.id)));
      if (!pending.length) {
        state.scorePending = 0;
        render();
        return;
      }
      ensureScores(pending, ctx, SCORE_CHUNK);
      state.scorePending = pending.length - Math.min(SCORE_CHUNK, pending.length);
      render();
    }, 0);
  }

  /**
   * Fast Hide (avoid) gate for not-yet-scored rows. Progressive Fit scoring used to
   * leave placeholders as excluded:false.
   */
  function quickExcluded(job) {
    if (!adapter.lockHideAvoided && state.unbans[job.id]) {
      return { excluded: false, excludedBy: "", excludedKey: null };
    }
    const stances = state.prefs.values || {};
    const values = job.values && typeof job.values === "object" ? job.values : {};
    const clashes = valueClashes(stances, values, dims);
    if (clashes.length) {
      return {
        excluded: true,
        excludedBy: clashes.map((d) => d.label).join(", "),
        excludedKey: clashes[0]?.key ?? null,
      };
    }
    // Catalog may lag; still hide BDS list names + Israel HQ/city signals while Fit is pending.
    if (stances.bds === "avoid") {
      const hit = matchBdsCompany(job.company, bdsIndex);
      if (hit) return { excluded: true, excludedBy: "BDS (Palestine solidarity)", excludedKey: "bds" };
      if (matchIsraelSignals(job, bdsIndex).length) {
        return { excluded: true, excludedBy: "BDS (Palestine solidarity)", excludedKey: "bds" };
      }
    }
    return { excluded: false, excludedBy: "", excludedKey: null };
  }

  /* ---------- markup ---------- */

  /** Values row: per-theme Lift/Hide labels (seek/avoid under the hood). BDS Hide locked for now. */
  const valuesRow = (d) => {
    const lockedBds = d.key === "bds";
    const more = `<details class="vrow-more"><summary>More info</summary>
      <p>${esc(d.help || "")}</p>
      ${d.how ? `<p>${esc(d.how)}</p>` : ""}
    </details>`;
    // Off = ignore. seek = lift aligned only. avoid = hide opposed + lift aligned.
    const radios = [
      ["", "Off"],
      ["seek", d.lift || "Lift"],
      ["avoid", d.hide || "Hide"],
    ].map(([v, t]) => {
      const disabled = lockedBds && v !== "avoid";
      return `<label class="${v || "ignore"}${disabled ? " is-locked" : ""}">
        <input type="radio" name="v-${d.key}" data-dim="${d.key}" value="${v}"
          ${disabled ? "disabled" : ""}><span>${esc(t)}</span></label>`;
    }).join("");
    return `<div class="vrow${lockedBds ? " vrow-locked" : ""}">
      <div class="vrow-text">
        <span class="vrow-label">${esc(d.label)}</span>
        <p class="vrow-brief">${esc(d.brief || "")}</p>
        ${more}
        ${lockedBds ? `<p class="vrow-lock-note">This setting cannot be changed at this moment.</p>` : ""}
      </div>
      <span class="seg" role="group" aria-label="${esc(d.label)} stance">${radios}</span>
    </div>`;
  };

  function controlHtml(t) {
    const head = `<span class="ctl-label">${t.label}</span><span class="ctl-hint">${t.hint}</span>`;
    let box;
    if (t.type === "single") {
      box = `<select class="box" data-key="${t.key}" aria-label="${t.label}"><option value="">Any</option>${options(t.options)}</select>`;
    } else {
      const panel = t.type === "multi"
        ? t.options.map(([v, x]) => `<label><input type="checkbox" data-key="${t.key}" value="${v}"> ${x}</label>`).join("")
        // Mobile bottom-sheet needs an explicit Close — the fixed panel covers the Values summary.
        : `<div class="values-sheet-head"><span>Values</span>
            <button type="button" class="btn ghost values-close" aria-label="Close values">Close</button></div>
          <p class="values-lead"><strong>Lift</strong> raises employers that match the theme. <strong>Hide …</strong> removes the opposed side (and still raises matches). Button labels name what each choice does.</p>${dims.map(valuesRow).join("")}`;
      const backdrop = t.type === "values"
        ? `<button type="button" class="values-backdrop" tabindex="-1" aria-label="Close values"></button>` : "";
      box = `<details class="pick" data-key="${t.key}"><summary class="box" aria-label="${t.label}"><span class="pick-val">Any</span></summary>
        ${backdrop}<div class="pick-panel${t.type === "values" ? " values-panel" : ""}">${panel}</div></details>`;
    }
    return `<div class="ctl" title="${esc(t.help)}">${head}${box}</div>`;
  }

  const select = (id, label, pairs) => `<select id="f-${id}" aria-label="${esc(label)}">${options(pairs)}</select>`;
  const heads = ["Fit", "Role", "Where", "Pay", "Shape", "Areas", "First seen", ...columns.map((c) => esc(c.label)), "Triage", "Open"];

  root.innerHTML = `
    <section class="main-col" aria-label="Job browser">
      <div class="strip-wrap">
        <div class="strip-head"><strong>Refine your list</strong><span>optional — re-ranks instantly</span>
          <span class="geo-status" id="geoStatus" role="status"></span><span class="strip-progress" id="stripProgress"></span></div>
        <div class="strip" id="strip">${TAILOR.map(controlHtml).join("")}</div>
        <div class="refine-values" id="refineValues">${controlHtml(VALUES_CTL)}</div>
        <div class="filters" id="filters">
          <div class="filter-group">
            <span class="filter-group-label">Search</span>
            <div class="filter-group-body">
              <input id="f-q" type="search" placeholder="Search title, company, or paste a domain" aria-label="Search">
              ${select("sort", "Sort", Object.entries(sorts).map(([k, s]) => [k, `Sort: ${s.label}`]))}
            </div>
          </div>
          <div class="filter-group">
            <span class="filter-group-label">Place</span>
            <div class="filter-group-body">
              <select id="f-city" aria-label="City"></select>
              <span class="place-pair" title="Preferred region; Near me ranks by distance from your IP">
                <select id="f-region" aria-label="Region"><option value="">Any region</option>${options(Object.entries(PLACE_LABELS))}</select>
                <button type="button" class="btn near-btn" id="nearBtn" aria-pressed="false">Near me</button>
              </span>
            </div>
          </div>
          <div class="filter-group">
            <span class="filter-group-label">List</span>
            <div class="filter-group-body">
              ${select("work", "Work style", WORK)}${select("added", "Added", ADDED)}
              ${select("mine", "My list", MINE)}
              ${extraFilters.map((x) => `<select id="f-x-${x.id}" aria-label="${esc(x.label)}">${options(x.options)}</select>`).join("")}
              <label class="chk" title="Hide postings that don't state pay"><input type="checkbox" id="f-paid"> Pay listed</label>
              ${adapter.lockHideAvoided
    ? `<span class="chk chk-locked" title="Avoided employers stay hidden on the public board">Avoided hidden (<span id="exclCount">0</span>)</span>`
    : `<label class="chk"><input type="checkbox" id="f-excl"> Show avoided (<span id="exclCount">0</span>)</label>`}
              <details class="more-filters"><summary>More</summary>
                ${select("seen", "Seen", SEEN)}
                <select id="f-source" aria-label="Source"></select>
                ${select("trust", "Minimum trust", TRUST)}
              </details>
              <button type="button" class="btn ghost" id="resetBtn">Reset</button>
            </div>
          </div>
        </div>
      </div>
      <div id="marketChartMount"></div>
      <div id="drillNav" class="drill-nav" hidden>
        <button type="button" class="btn primary" data-market-back>← All roles</button>
        <span class="drill-nav-here" id="drillNavLabel"></span>
        <button type="button" class="btn ghost" data-market-clear title="Clear the role/employer space filter">Clear role filter</button>
      </div>
      <div class="list-switch" role="group" aria-label="Choose how to browse">
        <div class="list-switch-pane">
          <p class="list-switch-label">Browse as</p>
          <div class="list-switch-btns">
            <button type="button" class="btn ghost" id="viewJobsBtn" aria-pressed="true">Job listings</button>
            <button type="button" class="btn ghost" id="viewRowsBtn" aria-pressed="false">Roles &amp; employers</button>
          </div>
        </div>
        <label class="only-matches" title="When Interests are set, hide jobs that do not match them">
          <input type="checkbox" id="onlyMatches" data-toggle="onlyMatches">
          <span class="only-matches-ui" aria-hidden="true"></span>
          <span class="only-matches-text">Only show interest matches</span>
        </label>
        <p class="legend"><span id="resultsSub"></span></p>
      </div>
      <div id="jobsBlock">
        <div class="table-wrap"><table class="jobs">
          <thead><tr>${heads.map((h) => `<th>${h}</th>`).join("")}</tr></thead>
          <tbody id="tbody"></tbody></table></div>
        <div class="pager" id="pager" hidden></div>
        ${adapter.note ? `<p class="fine">${esc(adapter.note)}</p>` : ""}
      </div>
      <div id="marketRowsMount" hidden></div>
    </section>
    <aside class="side-pane" aria-live="polite">
      <div class="tabs" role="tablist">
        <button type="button" class="tab on" id="tabJob" role="tab" aria-selected="true" aria-controls="jobPane">Job</button>
        <button type="button" class="tab" id="tabResume" role="tab" aria-selected="false" aria-controls="resumePane">${extras.resumeLabel || "Documents"}</button>
        <button type="button" class="tab" id="tabValues" role="tab" aria-selected="false" aria-controls="valuesPane">Values</button>
      </div>
      <div class="pane" id="jobPane" role="tabpanel"></div>
      <div class="pane" id="resumePane" role="tabpanel" hidden></div>
      <div class="pane" id="valuesPane" role="tabpanel" hidden></div>
    </aside>`;

  /* ---------- tailor card ---------- */

  function syncStrip() {
    const p = state.prefs;
    // Strip + Values share the refine card; filters use f-* ids (not data-key).
    const refine = $(".strip-wrap");
    refine.querySelectorAll("select[data-key]").forEach((s) => { s.value = p[s.dataset.key] ?? ""; });
    refine.querySelectorAll("input[type=checkbox][data-key]").forEach((c) => { c.checked = p[c.dataset.key].includes(c.value); });
    const onlyEl = $("#onlyMatches");
    if (onlyEl) onlyEl.checked = p.onlyMatches;
    refine.querySelectorAll("input[data-dim]").forEach((r) => {
      const cur = p.values[r.dataset.dim];
      r.checked = r.value === "" ? !cur || cur === "ignore" : cur === r.value;
    });
    const stances = Object.values(p.values).filter((s) => s === "seek" || s === "avoid");
    const seeks = stances.filter((s) => s === "seek").length, avoids = stances.length - seeks;
    const summary = {
      domains: !p.domains.length ? "Any" : p.domains.length === 1 ? DOMAINS.find((d) => d.key === p.domains[0])?.label : `${p.domains.length} selected`,
      values: !stances.length ? "Any" : [seeks && `${seeks} lift`, avoids && `${avoids} hide`].filter(Boolean).join(" · "),
    };
    for (const [key, text] of Object.entries(summary)) $(`details[data-key="${key}"] .pick-val`).textContent = text;
    const answered = [p.domains.length, stances.length, p.level, p.minPay, p.region].filter(Boolean).length;
    $("#stripProgress").textContent = `${answered}/5 answered`; // Interests · Values · Experience · Min pay · Region
    const reg = $("#f-region");
    if (reg && reg.value !== (p.region || "")) reg.value = p.region || "";
    syncNearUi();
  }

  function onStripChange(e) {
    const t = e.target, p = state.prefs;
    if (t.dataset.toggle) p[t.dataset.toggle] = t.checked;
    else if (t.dataset.dim) {
      if (t.dataset.dim === "bds") {
        // Locked — never accept Ignore/Seek from a crafted DOM edit.
        if (t.value !== "avoid") adapter.onBdsAttempt?.(t.value === "seek" ? "prefer" : "off");
        p.values.bds = "avoid";
      } else if (t.value) p.values[t.dataset.dim] = t.value;
      else p.values[t.dataset.dim] = "ignore"; // explicit ignore (not seed default)
    }
    else if (t.type === "checkbox") {
      const set = new Set(p[t.dataset.key]);
      if (t.checked) set.add(t.value); else set.delete(t.value);
      if (set.size > MAX_DOMAINS) { set.delete(t.value); t.checked = false; }
      p[t.dataset.key] = [...set];
    } else if (t.dataset.key) p[t.dataset.key] = t.value;
    else return;
    p.values.bds = "avoid"; // belt-and-suspenders with the locked BDS control
    // Tailor edits Fit scores — switch sort to Best match so the table visibly reorders.
    const sortEl = $("#f-sort");
    if (sortEl && sortEl.value !== "fit" && sortEl.value !== "location") {
      sortEl.value = "fit";
      state.prefs.sort = "fit";
    }
    // No toast on Values clicks — the table re-rank is enough feedback, and a fixed
    // ink toast was reading as a heavy black bar in Firefox.
    syncStrip();
    saveTailor();
    render();
  }

  /* ---------- near me (opt-in IP geolocation) ---------- */

  function syncNearUi() {
    const { nearMe } = state.prefs;
    $("#nearBtn").classList.toggle("on", nearMe);
    $("#nearBtn").setAttribute("aria-pressed", String(nearMe));
    $("#geoStatus").textContent = state.geoMsg || (!nearMe ? "" : state.geo ? `Near ${geoLabel(state.geo)}` : "Finding your location…");
  }

  async function toggleNearMe() {
    const p = state.prefs;
    p.nearMe = !p.nearMe;
    state.geoMsg = "";
    syncNearUi();
    if (!p.nearMe) return render();
    if (!state.geo) { render(); state.geo = await detectGeo(); }
    if (!state.geo) {
      p.nearMe = false;
      state.geoMsg = "Couldn't determine your location — pick a City instead.";
    } else if ($("#f-sort").value === "fit") {
      $("#f-sort").value = "location"; // nearest-first is what "Near me" implies
    }
    syncNearUi();
    readFilters();
  }

  /* ---------- filters ---------- */

  function fillFilterOptions() {
    const cityEl = $("#f-city");
    const sourceEl = $("#f-source");
    const prevCity = cityEl?.value || "";
    const prevSource = sourceEl?.value || "";
    // When avoided rows are hidden, don't advertise cities that only exist on those rows
    // (e.g. Tel Aviv under locked BDS Avoid).
    const showAvoided = !adapter.lockHideAvoided && state.filters?.excl;
    const bdsAvoid = (state.prefs.values || {}).bds === "avoid";
    const counts = {};
    jobs.forEach((j) => {
      if (!j.city) return;
      if (!showAvoided && quickExcluded(j).excluded) return;
      // BDS Avoid is always-on: never list Israel-linked cities, even if a row slipped past.
      if (bdsAvoid && (matchIsraelSignals(j, bdsIndex).length || isIsraelCityLabel(j.city, bdsIndex))) {
        return;
      }
      counts[j.city] = (counts[j.city] || 0) + 1;
    });
    const cities = Object.keys(counts).sort((a, b) => (a === "Remote" ? -1 : b === "Remote" ? 1 : a.localeCompare(b)));
    cityEl.innerHTML = `<option value="">Any city</option>` + cities.map((c) => `<option value="${esc(c)}">${esc(c)} (${counts[c]})</option>`).join("");
    if (prevCity && counts[prevCity]) cityEl.value = prevCity;
    else if (prevCity) cityEl.value = "";

    const sources = [...new Set(jobs.map((j) => j.source).filter(Boolean))].sort();
    sourceEl.innerHTML = `<option value="">Any source</option>` + sources.map((s) => `<option>${esc(s)}</option>`).join("");
    if (prevSource && sources.includes(prevSource)) sourceEl.value = prevSource;
  }

  function writeFilters() {
    const defaults = { q: "", sort: state.prefs.sort, city: "", region: state.prefs.region || "", work: "",
      added: "", seen: "", source: "", trust: "0", mine: "", paid: false, excl: false };
    for (const k of [...FILTER_FIELDS, ...MORE_FILTERS]) {
      const el = $(`#f-${k}`);
      if (!el) continue;
      if (el.type === "checkbox") el.checked = defaults[k]; else el.value = defaults[k];
    }
    for (const x of extraFilters) $(`#f-x-${x.id}`).value = x.value ?? "";
  }

  function readFilters() {
    const f = {};
    for (const k of [...FILTER_FIELDS, ...MORE_FILTERS]) {
      const el = $(`#f-${k}`);
      if (!el) continue;
      f[k] = el.type === "checkbox" ? el.checked : el.value;
    }
    f.q = (f.q || "").trim().toLowerCase();
    // Public demo: never honor Show avoided — DevTools can't flip this back on.
    if (adapter.lockHideAvoided) f.excl = false;
    state.filters = f;
    state.x = Object.fromEntries(extraFilters.map((x) => [x.id, $(`#f-x-${x.id}`).value]));
    state.page = 0; // filter changes always return to the first page
    // Region is both a filter control and a Fit preference — keep them in sync.
    if ((state.prefs.region || "") !== (f.region || "")) {
      state.prefs.region = f.region || "";
      saveTailor();
      syncStrip();
    }
    if (state.prefs.sort !== f.sort) { state.prefs.sort = f.sort; saveTailor(); }
    render();
  }

  function resetAll() {
    state.prefs = { ...restore(), nearMe: false }; // the app's own defaults, not the last visit
    state.geoMsg = "";
    state.marketDomain = null;
    state.marketCompany = null;
    state.marketLevel = "overview";
    saveTailor();
    writeFilters();
    syncStrip();
    readFilters();
  }

  /** Human label for a chart domain key (includes the synthetic Untagged bucket). */
  function marketDomainLabel(key) {
    if (key === "_other") return "Untagged roles";
    return (DOMAINS.find((d) => d.key === key) || {}).label || key || "";
  }

  /** Open a domain drill-in (companies) and filter Interests to that domain. */
  function openMarketDomain(key) {
    state.marketLevel = "domain";
    state.marketDomain = key || null;
    state.marketCompany = null;
    if (key === "_other") {
      // Chart-only bucket — not a Tailor Interest topic; passes() filters on marketDomain.
      state.prefs.domains = [];
      state.prefs.onlyMatches = false;
    } else if (key) {
      state.prefs.domains = [key];
      state.prefs.onlyMatches = true;
    }
    // Drill lands on Roles & employers; user can still switch to Job listings.
    setListView("rows", { persist: false });
    saveTailor();
    syncStrip();
    renderMarket();
    readFilters();
  }

  /** Toggle one company: expand jobs under its market row (click again to collapse). */
  function selectMarketCompany(key, label) {
    if (state.marketCompany === key) {
      state.marketCompany = null;
      renderMarket();
      readFilters();
      return;
    }
    state.marketCompany = key || null;
    // Expanding an employer is a rows interaction — show that list.
    setListView("rows", { persist: false });
    renderMarket();
    readFilters();
    requestAnimationFrame(() => {
      $("#marketInline")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
    if (label) adapter.notify?.(`${label} — focused in Roles & employers`);
  }

  /** Compact job list injected under the selected employer in the market list. */
  function marketInlineJobsHtml(companyKey) {
    // Same domain scope as the employer row count — never mix in other Interest tags.
    const matched = jobs.filter((j) =>
      (j.company || "").trim().toLowerCase() === companyKey && inMarketDomain(j));
    const ctx = scoreCtx();
    syncScoreCacheKey();
    const limit = 10;
    const rows = matched.slice(0, limit).map((j) => {
      const r = scoreOne(j, ctx);
      const pay = formatPay(j) || "";
      return `<button type="button" class="market-job" data-market-job="${esc(j.id)}">
        <span class="fit ${r.excluded ? "lo" : tone(r.score)}">${r.excluded ? "—" : r.score}</span>
        <span class="market-job-body">
          <span class="market-job-title">${esc(j.title || "Role")}</span>
          <span class="market-job-meta">${esc([j.location, pay].filter(Boolean).join(" · ") || "—")}</span>
        </span>
      </button>`;
    }).join("");
    const more = matched.length > limit
      ? `<p class="fine">Showing ${limit} of ${matched.length} — open Job listings for the rest.</p>`
      : "";
    const domainBit = state.marketDomain && state.marketDomain !== "_other"
      ? ` in ${marketDomainLabel(state.marketDomain)}`
      : state.marketDomain === "_other" ? " (untagged)" : "";
    return `<p class="market-inline-lead">${matched.length} posting${matched.length === 1 ? "" : "s"}${domainBit} — tap one for details (opens Job listings), or the employer again to collapse.</p>
      <div class="market-job-list">${rows || `<p class="fine">No postings for this employer in this role.</p>`}</div>
      ${more}`;
  }

  /** Leave employer-space drill and return to the role overview chart. */
  function marketBack() {
    state.marketLevel = "overview";
    state.marketCompany = null;
    state.marketDomain = null;
    state.prefs.onlyMatches = false;
    state.prefs.domains = [];
    setListView("jobs", { persist: false });
    saveTailor();
    syncStrip();
    renderMarket();
    readFilters();
  }

  function clearMarketFilter() {
    state.marketLevel = "overview";
    state.marketDomain = null;
    state.marketCompany = null;
    state.prefs.onlyMatches = false;
    state.prefs.domains = [];
    setListView("jobs", { persist: false });
    saveTailor();
    syncStrip();
    renderMarket();
    readFilters();
  }

  function setListView(view, { persist = true } = {}) {
    state.listView = view === "rows" ? "rows" : "jobs";
    if (persist) saveJson(KEY.listView, { view: state.listView });
    syncListViewUi();
    renderMarket();
  }

  function syncListViewUi() {
    const jobs = state.listView === "jobs";
    const drilled = state.marketLevel === "domain";
    const jobsBlock = $("#jobsBlock");
    const rowsMount = $("#marketRowsMount");
    if (jobsBlock) jobsBlock.hidden = !jobs;
    if (rowsMount) rowsMount.hidden = jobs;
    const jobsBtn = $("#viewJobsBtn");
    const rowsBtn = $("#viewRowsBtn");
    if (jobsBtn) {
      jobsBtn.classList.toggle("primary", jobs);
      jobsBtn.setAttribute("aria-pressed", jobs ? "true" : "false");
    }
    if (rowsBtn) {
      rowsBtn.textContent = drilled ? "Employers" : "Roles & employers";
      rowsBtn.classList.toggle("primary", !jobs);
      rowsBtn.setAttribute("aria-pressed", jobs ? "false" : "true");
    }
    const nav = $("#drillNav");
    const navLabel = $("#drillNavLabel");
    if (nav) {
      nav.hidden = !drilled;
      if (navLabel) navLabel.textContent = marketDomainLabel(state.marketDomain);
    }
  }

  function renderMarket() {
    const chartMount = $("#marketChartMount");
    const rowsMount = $("#marketRowsMount");
    if (!chartMount) return;
    const pressure = adapter.marketPressure || {};
    const companyPressure = adapter.companyPressure || {};
    let clusters;
    let domainLabel = "";
    if (state.marketLevel === "domain" && state.marketDomain) {
      clusters = marketSubclusters(jobs, state.marketDomain, { pressure, companyPressure });
      domainLabel = marketDomainLabel(state.marketDomain);
    } else {
      clusters = marketClusters(jobs, { pressure });
    }
    const selectedKey = state.marketLevel === "domain" ? state.marketCompany : state.marketDomain;
    const inlineHtml = state.marketCompany ? marketInlineJobsHtml(state.marketCompany) : "";
    const shared = {
      clusters,
      level: state.marketLevel,
      domainKey: state.marketDomain,
      domainLabel,
      selectedKey,
      inlineHtml,
    };
    chartMount.innerHTML = marketChartHtml(shared);
    if (rowsMount) rowsMount.innerHTML = marketRowsHtml(shared);
    syncListViewUi();
  }
  /** Hosts/domains visible on a posting (apply URL + trust contacts). */
  function jobHosts(job) {
    const out = [];
    try {
      if (job.url) out.push(new URL(job.url).hostname.replace(/^www\./i, "").toLowerCase());
    } catch { /* bad URL */ }
    for (const d of job.trust?.contacts?.domains || []) out.push(String(d).toLowerCase());
    return [...new Set(out.filter(Boolean))];
  }

  /** Normalize a pasted domain or email address for search / reporting. */
  function asDomain(q) {
    let s = String(q || "").trim().toLowerCase().replace(/^https?:\/\//, "").replace(/^@/, "");
    if (s.includes("@")) s = s.split("@").pop() || "";
    s = s.split("/")[0].split("?")[0].replace(/^www\./, "");
    return /\./.test(s) ? s : "";
  }

  /** Automatic + shared lookalike hits for this posting (never a user paste-to-report flow). */
  function domainHits(job) {
    const hosts = jobHosts(job);
    const hits = [];
    const seen = new Set();
    // Trust scoring already ran domain_squat on apply host / contacts.
    for (const s of job.trust?.squat || []) {
      if (!s?.domain || seen.has(s.domain)) continue;
      seen.add(s.domain);
      hits.push({
        domain: s.domain,
        how: "auto",
        confirmed: true,
        note: s.note || "automatic lookalike / typo-squat check",
      });
    }
    for (const [domain, info] of Object.entries(flaggedDomains)) {
      if (seen.has(domain)) continue;
      if (hosts.some((h) => h === domain || h.endsWith(`.${domain}`) || domain.endsWith(`.${h}`))) {
        seen.add(domain);
        hits.push({ domain, ...info, how: "host" });
        continue;
      }
      const squat = domainSquat(job.company, domain, hosts);
      if (squat.suspect) {
        seen.add(domain);
        hits.push({ domain, ...info, how: "lookalike" });
      }
    }
    return hits;
  }

  function passesQuery(job, q) {
    if (!q) return true;
    if (`${job.title} ${job.company} ${job.location}`.toLowerCase().includes(q)) return true;
    const domain = asDomain(q);
    if (!domain) return false;
    const hosts = jobHosts(job);
    if (hosts.some((h) => h.includes(domain) || domain.includes(h))) return true;
    const squat = domainSquat(job.company, domain, hosts);
    return Boolean(squat.suspect || squat.match);
  }

  /** "My list" filter; blocked jobs stay hidden unless asked for. Applied follow-up uses mark timestamps. */
  function passesMine(id, selected) {
    const status = markStatus(id);
    if (selected === "everything") return true;
    if (selected === "unmarked") return !status;
    if (selected === "applied_stale") {
      if (status !== "applied") return false;
      const age = markAgeDays(id);
      return age !== null && age >= 7;
    }
    if (selected) return status === selected;
    return status !== "not_interested";
  }

  function passes(job) {
    const f = state.filters, p = state.prefs;
    if (!passesQuery(job, f.q)) return false;
    if (state.marketCompany) {
      const co = (job.company || "").trim().toLowerCase();
      if (co !== state.marketCompany) return false;
    }
    // Untagged chart column — jobs with no Interest domain tags.
    if (state.marketDomain === "_other" && (job.domains || []).length) return false;
    if (f.city && job.city !== f.city) return false;
    if (f.source && job.source !== f.source) return false;
    if (f.work && !WORK_TEST[f.work](job.work_mode || "")) return false;
    if (f.added !== "") {
      const age = ageDays(job);
      if (age === null || age > Number(f.added)) return false;
    }
    if (f.seen && adapter.seen.has(job.id) !== (f.seen === "seen")) return false;
    // Pay is compared in approximate USD so other currencies filter fairly. Like the pipeline's own
    // floor, a job is dropped only when its best-case pay is known and below the minimum.
    const top = payUsd(job)[1];
    if (f.paid && !top) return false;
    const min = Number(p.minPay) || 0;
    if (min && top && top < min) return false;
    if (p.onlyMatches && p.domains.length) {
      const tags = job.domains || [];
      if (!tags.some((d) => p.domains.includes(d))) return false;
    }
    if (!passesMine(job.id, f.mine)) return false;
    if ((job.trust?.score ?? 0) < Number(f.trust || 0)) return false;
    return extraFilters.every((x) => !state.x[x.id] || x.test(job, state.x[x.id]));
  }

  /* ---------- table ---------- */

  const scoreCtx = () => ({
    // Public demo: learned "Include anyway" unbans cannot bypass Avoid (esp. BDS).
    unbans: adapter.lockHideAvoided ? {} : state.unbans,
    unbanWeight: adapter.lockHideAvoided ? () => 0 : unbanWeight,
    geo: state.geo, dims, flaggedDomains,
    intel: adapter.intel || {}, bdsIndex,
  });

  function rowHtml(r) {
    const j = r.job, info = markInfo(j.id), mark = info.status, unseen = !adapter.seen.has(j.id);
    const reported = (j.report_count || 0) >= 2;
    const squatHits = domainHits(j);
    const classes = ["row", j.id === state.selectedId && "selected", r.excluded && "excluded", reported && "reported",
      squatHits.length && "domain-flagged", MARKS[mark]?.cls, unseen && "unseen"].filter(Boolean).join(" ");
    const shape = shapeMeters(r.meters, state.prefs);
    const glyphTitle = AXES.map((a) => `${a.label} ${Math.round(shape[a.key] ?? 0)}`).join(" · ");
    const days = ageDays(j);
    const url = safeUrl(j.url);
    const appliedAge = mark === "applied" ? markAgeDays(j.id) : null;
    const follow = appliedAge !== null
      ? `<span class="sub follow${appliedAge >= 7 ? " due" : ""}">Applied ${appliedAge === 0 ? "today" : `${appliedAge}d ago`}${appliedAge >= 7 ? " · follow up?" : ""}</span>`
      : "";
    return `<tr class="${classes}" data-id="${esc(j.id)}" tabindex="0">
      <td class="fit ${tone(r.score)}">${r.excluded ? "—" : r.score}</td>
      <td class="role"><strong>${esc(j.title)}</strong>${unseen ? '<span class="dot" title="Not opened yet"></span>' : ""}${isNewToday(j) ? '<span class="badge-new">NEW</span>' : ""}${
        reported ? `<span class="badge-rep" title="Community reports">${j.report_count}</span>` : ""}${
        squatHits.length ? `<span class="badge-domain" title="Flagged lookalike / typo-squat domain">domain⚠</span>` : ""}<span class="sub">${esc(j.company)}${
        r.level ? ` · ${esc(levelLabel(r.level))}` : ""}${
        r.excluded ? ` · <em class="ex-tag">avoided: ${esc(r.excludedBy)} · click to review</em>` : ""}</span>${follow}</td>
      <td class="where">${esc(j.location)}<span class="sub">${esc(workLabel(j))}</span></td>
      <td class="pay" title="${esc(usdHint(j))}">${esc(formatPay(j))}</td>
      <td class="glyph" title="${esc(glyphTitle)}">${radarSvg(shape, { tone: tone(r.score) })}</td>
      <td class="areas">${(j.domains || []).slice(0, 2).map((d) => `<span class="tag">${esc(d)}</span>`).join("")}</td>
      <td class="seen" title="${esc(j.first_seen || "")}">${ageLabel(days)}<span class="sub">${days === null ? "" : esc(shortDate(j.first_seen))}</span></td>
      ${columns.map((c) => `<td class="x-${esc(c.key)}">${c.cell(j)}</td>`).join("")}
      <td class="tri">${triageHtml(mark)}</td>
      <td class="open">${url ? `<a class="open-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">Open ↗</a>` : ""}</td>
    </tr>`;
  }

  function render() {
    // Refresh city options after Avoid stances change.
    fillFilterOptions();
    const ctx = scoreCtx();
    syncScoreCacheKey();
    const filtered = jobs.filter(passes);

    // Cheap newest-first order to choose which jobs to score before first paint / page flips.
    const bySeen = [...filtered].sort((a, b) =>
      (b.first_seen || "").localeCompare(a.first_seen || "") || String(a.id).localeCompare(String(b.id)));
    const pageSize = state.pageSize;
    const pageStart = Math.max(0, state.page) * pageSize;
    // Always score the visible page + neighbours (≈3 pages), plus the selected job.
    const primeSlice = bySeen.slice(0, Math.max(SCORE_PRIME, pageStart + pageSize * 2));
    ensureScores(primeSlice, ctx, SCORE_PRIME);
    if (state.selectedId) {
      const sel = jobById(state.selectedId);
      if (sel && passes(sel)) ensureScores([sel], ctx, 1);
    }

    const scored = filtered.map((job) => {
      const hit = scoreCache.get(cacheKey(job.id));
      if (hit) return { job, ...hit, pending: false };
      // Placeholder until idle Fit scoring catches up — Avoid must still apply immediately.
      const ex = quickExcluded(job);
      return {
        job, score: 0, level: null,
        excluded: ex.excluded, excludedBy: ex.excludedBy, excludedKey: ex.excludedKey,
        meters: {
          interest: 50, values: 50, location: 50, level: 50, pay: 50,
          trust: job.trust?.score ?? 50, cyber: 50,
        },
        why: [], whyChecklist: [], pending: true,
      };
    });

    const pendingN = scored.filter((r) => r.pending).length;
    state.scorePending = pendingN;
    const excluded = scored.filter((r) => r.excluded);
    const cmp = sorts[state.filters.sort]?.cmp || sorts.fit.cmp;
    // lockHideAvoided: always drop avoided rows (Show avoided is removed / ignored).
    const showAvoided = !adapter.lockHideAvoided && state.filters.excl;
    const rows = scored
      .filter((r) => showAvoided || !r.excluded)
      .sort((a, b) => {
        // Keep unfinished Fit scores at the bottom so the primed window stays stable.
        if (a.pending !== b.pending) return a.pending ? 1 : -1;
        return (a.excluded - b.excluded) || cmp(a, b);
      });

    // Keep the selection unless it vanished; explicit picks are pinned for this pass.
    if (!rows.some((r) => r.job.id === state.selectedId) && !state.pinSelect && adapter.autoSelect !== false) {
      state.selectedId = rows[0]?.job.id ?? null;
    }
    state.pinSelect = false;

    const pageCount = Math.max(1, Math.ceil(rows.length / pageSize));
    if (state.page >= pageCount) state.page = pageCount - 1;
    if (state.page < 0) state.page = 0;
    const start = state.page * pageSize;
    const pageRows = rows.slice(start, start + pageSize);
    // Score anything that landed on this page but was outside the prime window (e.g. pay sort).
    ensureScores(pageRows.map((r) => r.job), ctx, pageSize);
    for (let i = 0; i < pageRows.length; i++) {
      if (!pageRows[i].pending) continue;
      const hit = scoreCache.get(cacheKey(pageRows[i].job.id));
      if (hit) pageRows[i] = { job: pageRows[i].job, ...hit, pending: false };
    }

    const wrap = $(".table-wrap");
    const top = wrap?.scrollTop || 0;
    $("#tbody").innerHTML = pageRows.length ? pageRows.map(rowHtml).join("")
      : `<tr><td colspan="${heads.length}" class="empty">No jobs match. Loosen a filter or reset.</td></tr>`;
    if (wrap) wrap.scrollTop = top;

    $("#exclCount").textContent = excluded.length;
    const from = rows.length ? start + 1 : 0;
    const to = Math.min(rows.length, start + pageSize);
    const q = ($("#f-q")?.value || "").trim();
    const qBit = q ? ` · filter “${q}”` : "";
    const scoreBit = pendingN ? ` · ranking ${filtered.length - pendingN}/${filtered.length}…` : "";
    $("#resultsSub").textContent = rows.length
      ? `${from}–${to} of ${rows.length} listings (${jobs.length} total)${qBit}${scoreBit}`
      : `0 shown of ${jobs.length}${qBit}`;
    renderPager(pageCount, rows.length);
    renderJobPane(rows);
    if (state.tab === "resume") renderResume();
    if (state.tab === "values") renderValuesPane(rows);

    if (pendingN) scheduleScoreRemainder(filtered);
  }

  function renderPager(pageCount, total) {
    const el = $("#pager");
    if (!el) return;
    if (total <= state.pageSize) {
      el.hidden = true;
      el.innerHTML = "";
      return;
    }
    el.hidden = false;
    const p = state.page;
    el.innerHTML = `
      <button type="button" class="btn ghost" data-page="prev" ${p <= 0 ? "disabled" : ""}>← Prev</button>
      <span class="pager-status">Page ${p + 1} of ${pageCount}</span>
      <button type="button" class="btn ghost" data-page="next" ${p >= pageCount - 1 ? "disabled" : ""}>Next →</button>`;
  }

  /* ---------- side panel ---------- */

  function renderJobPane(rows) {
    const pane = $("#jobPane");
    const job = state.selectedId && jobById(state.selectedId);
    if (!job) {
      state.shownKey = "";
      pane.innerHTML = `<div class="pane-empty">Select a job to see details and its match shape.</div>`;
      return;
    }
    const r = rows.find((x) => x.job.id === job.id) || { job, ...scoreJob(job, state.prefs, scoreCtx()) };
    const mark = markStatus(job.id);
    const detail = state.detail.get(job.id);
    const records = state.mail[job.id] || [];
    const mailOpen = state.mailOpenId === job.id;
    // Skip identical re-renders (e.g. while typing in search) so the panel keeps its scroll position.
    const key = [job.id, mark, markAgeDays(job.id), r.score, r.excluded, Boolean(state.unbans[job.id]),
      state.detail.has(job.id), Boolean(detail), job.report_count || 0,
      records.map((e) => `${e.id}:${e.applied ? 1 : 0}:${e.shared ? 1 : 0}`).join(","),
      mailOpen ? "mail-open" : "mail-closed",
      adapter.hasReported?.(job.id) ? "1" : "0",
      Object.keys(flaggedDomains).sort().join(","),
      JSON.stringify(state.prefs.values)].join("|");
    if (key === state.shownKey) return;
    state.shownKey = key;

    const url = safeUrl(job.url);
    const open = url
      ? `<a class="btn primary lg" href="${esc(url)}" target="_blank" rel="noopener noreferrer">Open posting ↗</a>`
      : `<span class="btn disabled lg" title="Synthetic example used to demo avoided employers">Sample listing — no posting link</span>`;
    const on = (k) => (mark === k ? " on" : "");
    const pay = formatPay(job);
    const facts = [job.location, workLabel(job), pay === "—" ? "" : pay, r.level && levelLabel(r.level)].filter(Boolean).join(" · ");
    const loading = adapter.detail && state.detail.has(job.id) && !detail ? `<p class="fine">Loading details…</p>` : "";
    const appliedAge = mark === "applied" ? markAgeDays(job.id) : null;
    const follow = appliedAge !== null
      ? `<p class="follow-note${appliedAge >= 7 ? " due" : ""}">You marked Applied ${appliedAge === 0 ? "today" : `${appliedAge} day${appliedAge === 1 ? "" : "s"} ago`}.${
        appliedAge >= 7 ? " Consider a polite follow-up." : ""}</p>` : "";
    const reports = job.reports?.by_reason || {};
    const areas = (job.reports?.areas || []).filter(Boolean);
    const mailCommunity = Number(job.reports?.mail_trust) || 0;
    const mailCommunityCount = Number(job.reports?.mail_count) || 0;
    const already = Boolean(adapter.hasReported?.(job.id));
    const squatHits = domainHits(job);
    const hostHints = jobHosts(job);
    const reportCard = (job.report_count || mailCommunityCount || squatHits.length) > 0
      ? `<div class="card report-card"><h3>Community trust evidence</h3>
          ${job.report_count ? `<p><b>Posting reports:</b> ${job.report_count}</p>` : ""}
          <ul>${Object.entries(reports).map(([k, n]) =>
            `<li><b>${esc(REASON_LABEL[k] || k)}</b> — ${n} report${n === 1 ? "" : "s"}</li>`).join("")
            }</ul>
          ${mailCommunityCount ? `<p><b>Linked email evidence:</b> ${mailCommunityCount} message${
            mailCommunityCount === 1 ? "" : "s"} · ${mailCommunity > 0 ? "+" : ""}${mailCommunity} trust</p>` : ""}
          ${squatHits.length ? `<p><b>Lookalike domains:</b> ${esc(squatHits.map((h) =>
            `${h.domain}${h.how === "auto" ? " (auto)" : h.confirmed ? " (confirmed)" : ""}`).join(", "))}</p>` : ""}
          ${areas.length ? `<p class="fine">Reported from: ${esc(areas.join(", "))}</p>` : ""}
          <p class="fine">Posting reports and automatic lookalike checks lower Trust; strongly-linked email evidence may raise or lower it within strict caps.</p></div>` : "";
    const domainAlert = squatHits.length
      ? `<div class="domain-alert${squatHits.some((h) => h.confirmed || h.how === "auto") ? " confirmed" : ""}" role="status">
          <strong>Lookalike / typo-squat domain</strong>
          <p>${esc(squatHits.map((h) => h.domain).join(", "))}
            ${squatHits.some((h) => h.how === "auto")
              ? "— flagged automatically against the company name (folded into Trust)."
              : "— shared community flag."}
            Paste a domain in search to hunt related postings.</p>
        </div>` : "";
    const canReport = Boolean(adapter.report);
    pane.innerHTML = `<h2>${esc(job.company)}</h2>
      <div class="d-title">${esc(job.title)}</div>
      <div class="sub" title="${esc(usdHint(job))}">${esc(facts)}</div>
      <div class="sub">first seen ${esc(job.first_seen || "—")}${job.source ? ` · ${esc(job.source)}` : ""}</div>
      ${follow}${domainAlert}
      <div class="pane-actions">${open}
        <div class="pane-marks" role="group" aria-label="Your actions">
          <button type="button" class="btn ghost${on("interested")}" data-mark="interested">★ Save for review</button>
          <button type="button" class="btn ghost mail-trigger${mailOpen ? " on" : ""}" data-mail-toggle
            aria-expanded="${mailOpen}">✉ Check email</button>
          <button type="button" class="btn ghost${on("applied")}" data-mark="applied">✓ Applied</button>
          <button type="button" class="btn ghost${on("not_interested")}" data-mark="not_interested">✕ Block</button>
          ${r.excluded && !adapter.lockHideAvoided ? `<button type="button" class="btn ghost" data-unban="${esc(job.id)}">Include anyway</button>` : ""}
          ${state.unbans[job.id] && !adapter.lockHideAvoided ? `<button type="button" class="btn ghost" data-reban="${esc(job.id)}">Re-exclude</button>` : ""}
        </div>
        ${canReport ? `<div class="report-bar" role="group" aria-label="Community reports">
          <div class="report-bar-head">⚑ Community report</div>
          <p class="report-bar-note">Shared with every Fidajo visitor. Report a broken, expired, or scam posting — lookalike domains are detected automatically in Trust, not pasted here.</p>
          ${already
            ? `<p class="fine">You already reported this posting from this browser.</p>`
            : `<div class="report-reasons">
                <button type="button" class="btn ghost" data-report="broken">Broken link</button>
                <button type="button" class="btn ghost" data-report="expired">Expired / filled</button>
                <button type="button" class="btn ghost" data-report="scam">Scam / ghost</button>
              </div>`}
        </div>` : ""}
      </div>
      ${mailOpen ? `<div class="mail-box${records.length ? " has-mail" : ""}">
        <strong>Check a recruiter email for this job</strong>
        <span>Paste the message (or upload <code>.eml</code>). Auth, scam wording, hidden characters, links, and IP checks run automatically. Message stays local.
          <a href="/mail.html?company=${encodeURIComponent(job.company)}">Open full-page checker</a>.</span>
        <textarea class="mail-paste" data-mail-text rows="6" spellcheck="false" placeholder="Paste full email or headers here…"></textarea>
        <div class="mail-actions">
          <label class="btn ghost mail-upload">Upload .eml<input type="file" accept=".eml,message/rfc822,text/plain" data-mail-file hidden></label>
          <button type="button" class="btn primary" data-mail-scan>Check email</button>
        </div>
      </div>
      <div id="mailResult">${records.length
        ? `<p class="mail-timeline-head"><b>Email timeline</b> · ${records.length} message${records.length === 1 ? "" : "s"} · newest first</p>${
          [...records].sort((a, b) => String(b.at).localeCompare(String(a.at)))
            .map((e) => mailHtml(e, {
              activeCheckId: state.mailFocus?.jobId === job.id ? state.mailFocus.checkId : undefined,
            })).join("")}`
        : `<p class="fine">No emails checked for this job.</p>`}</div>` : ""}
      ${loading}${reportCard}${extras.jobExtras ? extras.jobExtras(job, detail, r) : ""}
      <p class="blurb">${esc(job.blurb) || "No description available."}</p>
      <p class="fine">Match shape, values evidence, and cyber hygiene live on the <b>Values</b> tab.</p>`;
  }

  function renderResume() {
    const job = state.selectedId ? jobById(state.selectedId) : null;
    extras.resumePane?.($("#resumePane"), { job, detail: job ? state.detail.get(job.id) : null, prefs: state.prefs });
  }

  function renderValuesPane(rows) {
    const pane = $("#valuesPane");
    if (!pane) return;
    const job = state.selectedId && jobById(state.selectedId);
    if (!job) {
      pane.innerHTML = `<div class="pane-empty">Select a job to see its match shape, values evidence, and cyber hygiene.</div>`;
      return;
    }
    const r = rows?.find((x) => x.job.id === job.id) || { job, ...scoreJob(job, state.prefs, scoreCtx()) };
    const about = adapter.intel?.[job.ck] || null;
    pane.innerHTML = `
      <h2>Values &amp; match shape</h2>
      <p class="sub">${esc(job.company)} · ${esc(job.title)}</p>
      ${shapeHtml(r, job, { prefs: state.prefs })}
      ${valuesHtml(job, about, state.prefs.values, dims, r.valuesEvidence)}
      ${shapeKeyHtml()}`;
  }

  function setTab(name) {
    state.tab = name;
    for (const t of ["job", "resume", "values"]) {
      const tab = $(`#tab${t === "job" ? "Job" : t === "resume" ? "Resume" : "Values"}`);
      if (!tab) continue;
      tab.classList.toggle("on", t === name);
      tab.setAttribute("aria-selected", String(t === name));
      $(`#${t}Pane`).hidden = t !== name;
    }
    if (name === "resume") renderResume();
    if (name === "values") renderValuesPane();
  }

  /** Soft green pulse on Job / Documents / Values so a job change is visible without hopping tabs. */
  function pulseTabs() {
    const el = $(".tabs");
    if (!el) return;
    el.classList.remove("tabs-pulse");
    // Force reflow so re-adding the class retriggers the animation.
    void el.offsetWidth;
    el.classList.add("tabs-pulse");
    clearTimeout(pulseTabs._t);
    pulseTabs._t = setTimeout(() => el.classList.remove("tabs-pulse"), 700);
  }

  /* ---------- actions ---------- */

  async function setMark(id, status) {
    const next = !status || markStatus(id) === status ? null : status; // clicking the active mark clears it
    try {
      await adapter.marks.set(id, next);
      adapter.notify?.(`${jobById(id)?.company || "Job"} → ${next ? MARKS[next].label : "cleared"}`);
    } catch (err) {
      adapter.notify?.(err.message);
    }
    render();
  }

  function selectRow(id) {
    const job = jobById(id);
    if (!job) return;
    const same = state.selectedId === id;
    // Keep the active tab + its scroll when browsing listings (don't hop back to Job).
    const pane = $(`#${state.tab}Pane`);
    const scrollTop = pane?.scrollTop || 0;
    state.selectedId = id;
    state.pinSelect = true; // keep this pick even if it briefly falls outside the scored window
    adapter.seen.add(id); // drops the blue "not opened yet" dot
    adapter.onSelect?.(job);
    if (!same) pulseTabs();
    if (adapter.detail && !state.detail.has(id)) {
      state.detail.set(id, null);
      adapter.detail(job)
        .then((d) => { state.detail.set(id, d); render(); })
        .catch((err) => { state.detail.delete(id); adapter.notify?.(err.message); render(); });
    }
    render();
    requestAnimationFrame(() => {
      const p = $(`#${state.tab}Pane`);
      if (p) p.scrollTop = scrollTop;
      // Narrow layout stacks list above detail — bring the side pane into view on pick.
      if (!same && window.matchMedia("(max-width: 980px)").matches) {
        $(".side-pane")?.scrollIntoView?.({ behavior: "smooth", block: "start" });
      }
    });
  }

  /** Clicks in the table or the job panel: triage marks, reversible avoids, community reports, row selection. */
  async function onAction(e) {
    if (e.target.closest("[data-mail-toggle]")) {
      state.mailOpenId = state.mailOpenId === state.selectedId ? null : state.selectedId;
      state.shownKey = "";
      render();
      return;
    }
    if (e.target.closest("[data-mail-clear]")) {
      if (state.selectedId) await clearMail(
        state.selectedId, e.target.closest("[data-mail-clear]").dataset.mailClear,
      );
      return;
    }
    if (e.target.closest("[data-mail-apply]")) {
      if (state.selectedId) await applyMailToTrust(
        state.selectedId, e.target.closest("[data-mail-apply]").dataset.mailApply,
      );
      return;
    }
    if (e.target.closest("[data-mail-focus]")) {
      const id = e.target.closest("[data-mail-focus]").dataset.mailFocus;
      const jobId = state.selectedId;
      if (!jobId || !id) return;
      state.mailFocus = { jobId, checkId: id };
      state.shownKey = "";
      render();
      return;
    }
    if (e.target.closest("[data-mail-scan]")) {
      const ta = $("#jobPane")?.querySelector("[data-mail-text]");
      if (ta?.value) ingestMail(ta.value);
      return;
    }
    const markBtn = e.target.closest("[data-mark]");
    if (markBtn) return void setMark(markBtn.closest("tr.row")?.dataset.id || state.selectedId, markBtn.dataset.mark);
    const un = e.target.closest("[data-unban], [data-reban]");
    if (un) {
      const id = un.dataset.unban || un.dataset.reban;
      if (un.dataset.unban) {
        const r = scoreJob(jobById(id), state.prefs, { ...scoreCtx(), unbans: {} });
        // Public demo: BDS (and any locked avoid) cannot be unbanned via UI or crafted clicks.
        if (adapter.lockHideAvoided && (r.excludedKey === "bds" || r.excluded)) {
          adapter.notify?.("Avoided employers stay hidden on the public board.");
          return;
        }
        state.unbans[id] = { category: r.excludedKey || "other", at: new Date().toISOString() };
      } else delete state.unbans[id];
      saveJson(KEY.unbans, state.unbans);
      return render();
    }
    if (e.target.closest("[data-report-open]")) {
      const box = e.target.closest(".report-bar")?.querySelector(".report-reasons");
      if (box) box.hidden = !box.hidden;
      return;
    }
    const rep = e.target.closest("[data-report]");
    if (rep && adapter.report) {
      const job = jobById(state.selectedId);
      if (!job) return;
      if (adapter.hasReported?.(job.id)) {
        adapter.notify?.("You already reported this posting.");
        return;
      }
      const reason = rep.dataset.report;
      const label = REASON_LABEL[reason] || reason;
      if (!window.confirm(`Report “${job.title}” at ${job.company} as ${label}?\n\nThis is shared with other Fidajo visitors and can lower or remove the posting.`)) return;
      try {
        await adapter.report(job, reason);
        job.report_count = (job.report_count || 0) + 1;
        job.reports = job.reports || { total: 0, by_reason: {}, areas: [] };
        job.reports.total = job.report_count;
        job.reports.by_reason[reason] = (job.reports.by_reason[reason] || 0) + 1;
        adapter.notify?.(`Reported as ${label}. Thank you.`);
        render();
      } catch (err) {
        adapter.notify?.(err.message || "Could not send report");
        render();
      }
      return;
    }
    if (e.target.closest("a") || e.target.closest("label.mail-upload")) return;
    const row = e.target.closest("tr.row");
    if (row) selectRow(row.dataset.id);
  }

  async function ingestMail(text) {
    const job = state.selectedId && jobById(state.selectedId);
    if (!job || !text?.trim()) return;
    // Catalog contacts only — never the domains we just attached (would self-match on replace).
    if (!job._trustBase && job.trust) {
      const t = job.trust;
      job._trustBase = {
        ...t,
        signals: [...(t.signals || [])],
        contacts: { emails: [...(t.contacts?.emails || [])], domains: [...(t.contacts?.domains || [])] },
      };
    }
    const known = job._trustBase?.contacts?.domains || job.trust?.contacts?.domains || [];
    const box = $("#mailResult");
    if (box) box.innerHTML = `<p class="fine">Checking email…</p>`;
    const evidence = await analyzeMail(text, {
      company: job.company,
      title: job.title,
      knownDomains: known,
      checkUrl: mailCheckUrl,
      intelUrl: mailIntelUrl,
    });
    const records = state.mail[job.id] || [];
    if (records.some((e) => e.id === evidence.id)) {
      adapter.notify?.("That email is already in this job's timeline");
      render();
      return;
    }
    state.mail[job.id] = [evidence, ...records].slice(0, 20);
    saveJson(KEY.mail, state.mail);
    state.shownKey = "";
    render();
    adapter.notify?.(`Checked ${evidence.domain || "email"} — apply only if it belongs to this job`);
  }

  async function applyMailToTrust(id, evidenceId) {
    const job = jobById(id);
    const records = state.mail[id] || [];
    const evidence = records.find((e) => e.id === evidenceId);
    if (!job || !evidence) return;
    if (evidence.recommendation === "discard") {
      adapter.notify?.("This email looks unrelated; discard it or keep it un-applied");
      return;
    }
    if (evidence.recommendation === "scam" || evidence.recommendation === "review") {
      if (!window.confirm(
        evidence.recommendation === "scam"
          ? `This appears related to ${job.company}, but likely fraudulent.\n\nApply it as negative trust evidence?`
          : `This email is inconclusive. Applying keeps it locally but contributes zero community trust. Continue?`,
      )) return;
    }
    evidence.applied = true;
    if (evidence.communityWeight !== 0 && adapter.shareMailEvidence) {
      try {
        const accepted = await adapter.shareMailEvidence(job, evidence);
        evidence.communityWeight = accepted?.weight ?? evidence.communityWeight;
        evidence.shared = true;
        job.reports = job.reports || {
          total: job.report_count || 0, by_reason: {}, areas: [], mail_count: 0, mail_trust: 0,
        };
        job.reports.mail_count = (job.reports.mail_count || 0) + 1;
        job.reports.mail_trust = Math.max(-15, Math.min(12,
          (job.reports.mail_trust || 0) + evidence.communityWeight));
      } catch (err) {
        adapter.notify?.(err.message || "Applied locally; community update failed");
      }
    }
    saveJson(KEY.mail, state.mail);
    state.shownKey = "";
    render();
    adapter.notify?.(evidence.shared
      ? "Applied email evidence locally and to bounded community trust"
      : "Applied email evidence locally; community trust unchanged");
  }

  async function clearMail(id, evidenceId) {
    const job = jobById(id);
    const evidence = (state.mail[id] || []).find((e) => e.id === evidenceId);
    if (evidence?.shared && adapter.retractMailEvidence) {
      if (!window.confirm("Remove this email and retract its community trust contribution?")) return;
      try {
        await adapter.retractMailEvidence(job, evidence);
      } catch (err) {
        adapter.notify?.(err.message || "Could not retract community evidence");
        return;
      }
      if (job?.reports) {
        job.reports.mail_count = Math.max(0, (job.reports.mail_count || 0) - 1);
        job.reports.mail_trust = Math.max(-15, Math.min(12,
          (job.reports.mail_trust || 0) - (evidence.communityWeight || 0)));
      }
    }
    state.mail[id] = (state.mail[id] || []).filter((e) => e.id !== evidenceId);
    if (!state.mail[id].length) delete state.mail[id];
    saveJson(KEY.mail, state.mail);
    state.shownKey = "";
    render();
    adapter.notify?.("Discarded email check");
  }

  function bindMailUpload() {
    const pane = $("#jobPane");
    pane.addEventListener("change", async (e) => {
      const input = e.target.closest("[data-mail-file]");
      if (!input?.files?.[0]) return;
      const f = input.files[0];
      try {
        await ingestMail(await f.text());
      } finally {
        input.value = ""; // allow re-uploading the same file
      }
    });
    // Auto-scan shortly after paste into the job-pane textarea.
    pane.addEventListener("paste", (e) => {
      const ta = e.target.closest("[data-mail-text]");
      if (!ta) return;
      setTimeout(() => { if (ta.value.trim().length >= 40) ingestMail(ta.value); }, 0);
    });
  }

  /* ---------- wiring ---------- */

  fillFilterOptions();
  writeFilters();
  syncStrip();
  const refine = $(".strip-wrap");
  // Tailor + Values live outside #filters; ignore bubbled filter change events.
  refine.addEventListener("change", (e) => {
    if (e.target.closest("#filters")) return;
    onStripChange(e);
  });
  // Lives next to the job list (outside the refine card).
  $("#onlyMatches")?.addEventListener("change", onStripChange);
  // Close Values sheet via Close button or dimmed backdrop (fixed panel covers the summary on mobile).
  refine.addEventListener("click", (e) => {
    // Disabled Off/Prefer radios do not fire change. The label click is the attempt.
    const locked = e.target.closest("label.is-locked");
    const lockedInput = locked?.querySelector('input[data-dim="bds"]');
    if (lockedInput) {
      adapter.onBdsAttempt?.(lockedInput.value === "seek" ? "prefer" : "off");
      return;
    }
    const closer = e.target.closest(".values-close, .values-backdrop");
    if (!closer) return;
    e.preventDefault();
    const pick = closer.closest("details.pick");
    if (pick) pick.open = false;
  });
  // Close an open popover when clicking elsewhere.
  document.addEventListener("click", (e) => {
    refine.querySelectorAll("details.pick[open]").forEach((d) => { if (!d.contains(e.target)) d.open = false; });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    refine.querySelectorAll("details.pick[open]").forEach((d) => { d.open = false; });
  });
  // Search is debounced so typing doesn't re-score every job per keystroke; other controls apply at once.
  const readSoon = debounce(readFilters, 120);
  $("#filters").addEventListener("input", (e) => (e.target.id === "f-q" ? readSoon() : readFilters()));
  $("#tabJob").addEventListener("click", () => setTab("job"));
  $("#tabResume").addEventListener("click", () => setTab("resume"));
  $("#tabValues")?.addEventListener("click", () => setTab("values"));
  $("#resetBtn").addEventListener("click", resetAll);
  $("#nearBtn").addEventListener("click", toggleNearMe);
  $("#tbody").addEventListener("click", onAction);
  $("#jobPane").addEventListener("click", onAction);
  // Market chart (above jobs) and employer drill list (below jobs) share the same handlers.
  const onMarketClick = (e) => {
    if (e.target.closest("[data-market-clear]")) {
      clearMarketFilter();
      return;
    }
    if (e.target.closest("[data-market-back]")) {
      marketBack();
      return;
    }
    const jobBtn = e.target.closest("[data-market-job]");
    if (jobBtn) {
      e.stopPropagation();
      // Stay on Roles & employers — only refresh the side pane so place in the list is kept.
      selectRow(jobBtn.dataset.marketJob);
      requestAnimationFrame(() => {
        $(".side-pane")?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
      });
      return;
    }
    const leaf = e.target.closest("[data-market-leaf]");
    if (leaf) {
      selectMarketCompany(leaf.dataset.marketLeaf, leaf.dataset.marketLeafLabel);
      return;
    }
    const col = e.target.closest("[data-market]");
    if (col) openMarketDomain(col.dataset.market);
  };
  const onMarketKey = (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const leaf = e.target.closest("[data-market-leaf]");
    if (leaf) {
      e.preventDefault();
      selectMarketCompany(leaf.dataset.marketLeaf, leaf.dataset.marketLeafLabel);
      return;
    }
    const col = e.target.closest("[data-market]");
    if (!col) return;
    e.preventDefault();
    openMarketDomain(col.dataset.market);
  };
  $("#marketChartMount")?.addEventListener("click", onMarketClick);
  $("#marketChartMount")?.addEventListener("keydown", onMarketKey);
  $("#marketRowsMount")?.addEventListener("click", onMarketClick);
  $("#marketRowsMount")?.addEventListener("keydown", onMarketKey);
  $("#drillNav")?.addEventListener("click", onMarketClick);
  $("#viewJobsBtn")?.addEventListener("click", () => setListView("jobs"));
  $("#viewRowsBtn")?.addEventListener("click", () => setListView("rows"));
  $("#pager")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-page]");
    if (!btn || btn.disabled) return;
    if (btn.dataset.page === "prev") state.page -= 1;
    if (btn.dataset.page === "next") state.page += 1;
    render();
    $(".table-wrap")?.scrollTo?.({ top: 0 });
  });
  bindMailUpload();
  $("#tbody").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.matches("tr.row")) selectRow(e.target.dataset.id);
  });
  // Table first (primed Fit scores), chart second — Browse should show listings ASAP.
  await new Promise((r) => requestAnimationFrame(() => r()));
  readFilters();
  renderMarket();

  // Deep-link: ?q=lookalike.domain or ?select=jobId&mail=1 — also accept email-check handoff.
  try {
    const params = new URLSearchParams(location.search);
    const q = (params.get("q") || "").trim();
    if (q) {
      const input = $("#f-q");
      if (input) { input.value = q; readFilters(); }
    }
    const selectId = params.get("select");
    if (selectId && jobById(selectId)) {
      if (params.get("mail") === "1") state.mailOpenId = selectId;
      selectRow(selectId);
    }
    const raw = sessionStorage.getItem("fidajo_mail_handoff");
    if (raw) {
      sessionStorage.removeItem("fidajo_mail_handoff");
      const handoff = JSON.parse(raw);
      const jid = handoff?.jobId;
      const evidence = handoff?.evidence;
      if (jid && evidence?.id && jobById(jid)) {
        const existing = state.mail[jid] || [];
        if (!existing.some((e) => e.id === evidence.id)) {
          state.mail[jid] = [evidence, ...existing].slice(0, 20);
          saveJson(KEY.mail, state.mail);
        }
        state.mailOpenId = jid;
        selectRow(jid);
        adapter.notify?.("Email check attached from the standalone checker");
      }
    }
  } catch { /* ignore bad handoff / URL */ }

  return {
    select: selectRow,
    getPrefs: () => state.prefs,
    getGeo: () => state.geo,
    unbanCount: () => Object.keys(state.unbans).length,
    setQuery(q) {
      const input = $("#f-q");
      if (input) input.value = q || "";
      readFilters();
    },
  };
}
