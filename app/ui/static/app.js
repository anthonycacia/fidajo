/**
 * Private board adapter. The board itself (Tailor card, filters, table, side panel) is the same
 * /shared/board.js the public demo runs. This file supplies what only the owner has: the
 * authenticated /api, server-side marks and "opened" state, the AI rationale and tailored documents,
 * and the pipeline-only filters, columns and sorts.
 *
 * Privacy boundary: private fields stay in `rows` below and never enter the job objects handed to the
 * shared board; nothing under /shared/ reads or names them.
 */
import { mountBoard } from "/shared/board.js";
import { DOMAINS } from "/shared/domains.js";
import { PAY_STEPS } from "/shared/score.js";
import { MARKS, esc } from "/shared/lib.js";

const $ = (sel) => document.querySelector(sel);
const rows = new Map(); // job id (string) -> raw API row, including private fields
const REPORTED_KEY = "jobhunt_reported_v1";
const num = (v) => (v == null ? "–" : Math.round(v));
const AREAS = ["Boston area", "Remote", "Elsewhere", "Remote (non-US)", "Unknown"];
let csrfToken = "";

/** Stand-in for the rare posting the public catalog skips, so the board can assume a complete job. */
const NO_SHAPE = {
  ck: "", domains: [], mode: "anywhere", work_mode: "Unclear", values: {}, blurb: "", city: null, remote: false,
  trust: { score: 50, label: "unknown", signals: [], contacts: {} },
};

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

let toastTimer;
function toast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 1400);
}

/** Public-shaped job for the board: identity, pay and the server-computed shape (topics, place, values, trust). */
function toJob(r) {
  const id = String(r.id);
  rows.set(id, r);
  return {
    id, company: r.company, title: r.title, location: r.location, url: r.url, source: r.source,
    first_seen: (r.first_seen || "").slice(0, 10),
    salary_min: r.salary_min, salary_max: r.salary_max, salary_currency: r.salary_currency,
    pay_usd_min: r.pay_usd_min, pay_usd_max: r.pay_usd_max,
    report_count: r.report_count || 0,
    reports: r.reports || null,
    ...(r.shape || NO_SHAPE),
  };
}

/* ---------- private extras: pipeline filters, columns, sorts, and the two panels ---------- */

/** Extra bullets/cards on the Job tab: AI rationale + keyword overlap once detail is loaded. */
const jobExtras = (job, detail) => {
  const r = rows.get(job.id);
  const meta = detail?.meta;
  return `<div class="sub">${esc(r.status)} · AI fit <b>${num(r.fit_score)}</b> · rule ${num(r.rule_score)}</div>
    ${detail?.fit_rationale ? `<div class="card"><h3>Why it fits</h3><p>${esc(detail.fit_rationale)}</p></div>` : ""}
    ${meta ? `<div class="card"><h3>Keywords</h3>
      <p><b>Matched:</b> ${esc((meta.keywords_matched || []).join(", ") || "–")}</p>
      <p><b>Missing:</b> ${esc((meta.keywords_missing || []).join(", ") || "–")}</p>
      ${(meta.flags || []).length ? `<p class="fine">Flags: ${esc(meta.flags.join("; "))}</p>` : ""}</div>` : ""}`;
};

/** Second tab: tailored resume / cover letter / posting text, plus downloads. */
function documentsPane(el, { job, detail }) {
  const key = `${job?.id}|${Boolean(detail)}`;
  if (el.dataset.key === key) return; // keep cards open while the board re-renders around them
  el.dataset.key = key;
  if (!job || !detail) {
    el.innerHTML = `<div class="pane-empty">${job ? "Loading…" : "Select a job to see its posting, resume and cover letter."}</div>`;
    return;
  }
  const downloads = (detail.files || []).map((n) =>
    `<a class="btn ghost" href="/job/${job.id}/file/${encodeURIComponent(n)}">${esc(n)}</a>`).join("");
  const docs = (detail.docs || []).map((d, i) =>
    `<details class="card" ${i === 0 ? "open" : ""}><summary>${esc(d.title)}</summary><pre>${esc(d.text)}</pre></details>`).join("");
  el.innerHTML = `${downloads ? `<div class="downloads">${downloads}</div>` : ""}${docs}`;
}

const buildExtras = (roles) => ({
  resumeLabel: "Documents",
  resumePane: documentsPane,
  jobExtras,
  columns: [
    { key: "ai", label: "AI fit", cell: (j) => `<b>${num(rows.get(j.id).fit_score)}</b>` },
    { key: "stage", label: "Pipeline", cell: (j) => `<span class="pill">${esc(rows.get(j.id).status)}</span>` },
  ],
  filters: [
    { id: "view", label: "Pipeline", value: "tailored",
      options: [["tailored", "Pipeline: tailored"], ["queued", "Queued"], ["all", "All tracked"]],
      test: (j, v) => v === "all" || rows.get(j.id).status === (v === "tailored" ? "done" : "queued") },
    { id: "role", label: "Role", options: [["", "Any role"], ...roles.map((g) => [g, g])],
      test: (j, v) => rows.get(j.id).role_group === v },
    { id: "area", label: "Area", options: [["", "Any area"], ...AREAS.map((a) => [a, a])],
      test: (j, v) => String(rows.get(j.id).where || "").startsWith(v) },
  ],
  sorts: {
    ai: { label: "AI fit", cmp: (a, b) => (rows.get(b.job.id).fit_score ?? -1) - (rows.get(a.job.id).fit_score ?? -1) },
    rule: { label: "Rule score", cmp: (a, b) => (rows.get(b.job.id).rule_score ?? -1) - (rows.get(a.job.id).rule_score ?? -1) },
  },
});

/* ---------- boot ---------- */

async function boot() {
  const data = await api("/api/jobs");
  try {
    const s = await fetch("/api/public/session", { credentials: "same-origin", cache: "no-store" });
    if (s.ok) csrfToken = (await s.json()).csrf || "";
  } catch { /* reports will fail closed until refresh */ }
  const jobs = data.jobs.map(toJob);
  const target = data.profile.minPay;
  const reported = (() => {
    try { return JSON.parse(localStorage.getItem(REPORTED_KEY)) || {}; } catch { return {}; }
  })();
  const saveReported = () => {
    try { localStorage.setItem(REPORTED_KEY, JSON.stringify(reported)); } catch { /* blocked */ }
  };
  const board = await mountBoard($("#board"), {
    jobs,
    intel: data.intel,
    prefix: "jobhunt",
    autoSelect: false, // selecting fetches detail, which marks the job opened on the server
    seed: {
      // Interests: the mission-driven topics the pipeline's own keywords favour; the rest is the owner's profile.
      domains: DOMAINS.filter((d) => d.mission).map((d) => d.key).slice(0, 5),
      minPay: String(PAY_STEPS.filter(([v]) => v <= target).pop()?.[0] ?? ""),
      region: data.profile.region,
      values: data.profile.values,
      sort: "ai",
    },
    marks: {
      get: (id) => {
        const r = rows.get(id);
        return r?.user_status ? { status: r.user_status, at: r.user_status_at || null } : undefined;
      },
      async set(id, status) {
        const res = await api(`/api/jobs/${id}/mark`, { method: "POST", body: JSON.stringify({ status }) });
        Object.assign(rows.get(id), { user_status: res.user_status, user_status_at: res.user_status_at });
      },
    },
    seen: {
      has: (id) => Boolean(rows.get(id)?.viewed_at),
      // The detail fetch marks the job opened server-side; mirror it locally so the dot clears at once.
      add(id) { const r = rows.get(id); if (r && !r.viewed_at) r.viewed_at = new Date().toISOString(); },
    },
    detail: (job) => api(`/api/jobs/${job.id}`),
    onSelect: (job) => history.replaceState(null, "", `#job-${job.id}`),
    notify: toast,
    hasReported: (id) => Boolean(reported[id]),
    flaggedDomains: data.flagged_domains || {},
    async report(job, reason) {
      if (reported[job.id]) throw new Error("You already reported this posting.");
      const res = await fetch("/api/public/report", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
        },
        body: JSON.stringify({ job_id: job.id, url: job.url, reason, source: "private-board" }),
      });
      if (res.status === 409) {
        reported[job.id] = 1;
        saveReported();
        throw new Error("You already reported this posting.");
      }
      if (res.status === 429) throw new Error("Too many reports — try again later.");
      if (res.status === 403) throw new Error("Report blocked (refresh the page and try again).");
      if (!res.ok) throw new Error("report failed");
      reported[job.id] = 1;
      saveReported();
    },
    async shareMailEvidence(job, evidence) {
      const res = await fetch("/api/public/mail-evidence", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
        },
        body: JSON.stringify({
          job_id: job.id,
          fingerprint: evidence.id,
          domain: evidence.domain,
          relation: evidence.relation,
          security: evidence.security,
          weight: evidence.communityWeight,
          recommendation: evidence.recommendation,
        }),
      });
      if (res.status === 409) throw new Error("This email evidence was already counted.");
      if (res.status === 429) throw new Error("Too many email submissions — try again later.");
      if (!res.ok) throw new Error("Could not update community trust.");
      return res.json();
    },
    async retractMailEvidence(job, evidence) {
      const res = await fetch("/api/public/mail-evidence", {
        method: "DELETE",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
        },
        body: JSON.stringify({ job_id: job.id, fingerprint: evidence.id }),
      });
      if (!res.ok) throw new Error("Could not retract community evidence.");
    },
    extras: buildExtras(data.roles),
  });
  $("#count").textContent = `${jobs.length} jobs tracked`;
  const m = location.hash.match(/^#job-(\d+)$/);
  if (m && rows.has(m[1])) board.select(m[1]);
}

boot().catch((e) => {
  $("#board").innerHTML = `<p class="pane-empty">Failed to load: ${esc(e.message)}</p>`;
});
