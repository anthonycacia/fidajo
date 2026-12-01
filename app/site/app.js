/**
 * Fidajo demo adapter. Shared board (/lib/board.js) owns Tailor/filters/table/panel;
 * this file loads the catalog, persists marks/seen locally, Documents tab, and community reports.
 *
 * Landing (index.html) is marketing landing. Browse (browse.html) is its own document so
 * Back/Forward use real history instead of a hash SPA that resets when you leave.
 */
import { DOMAINS } from "/lib/domains.js";
import { inferCity } from "/lib/score.js";
import { mountBoard } from "/lib/board.js";
import { esc, loadJson, saveJson } from "/lib/lib.js";
import { mountSiteChrome } from "./notify.js";
import { buildCover, buildResume, coverHtml, resumeHtml } from "./resume.js";

const MARKS_KEY = "fidajo_marks_v2"; // {id: {status, at}} — v1 was bare status strings
const VIEWED_KEY = "fidajo_viewed_v1";
const REPORTED_KEY = "fidajo_reported_v1";
const $ = (sel) => document.querySelector(sel);
const labels = Object.fromEntries(DOMAINS.map((d) => [d.key, d.label]));
let csrfToken = "";

/** Migrate v1 bare-status marks so Applied follow-up has a timestamp going forward. */
function loadMarks() {
  const raw = loadJson(MARKS_KEY);
  if (raw && Object.keys(raw).length) return raw;
  const legacy = loadJson("fidajo_marks_v1");
  const out = {};
  for (const [id, status] of Object.entries(legacy || {})) {
    if (typeof status === "string") out[id] = { status, at: null };
  }
  if (Object.keys(out).length) saveJson(MARKS_KEY, out);
  return out;
}

async function loadCatalog() {
  try {
    const res = await fetch("/api/public/jobs", { cache: "no-store", credentials: "same-origin" });
    if (res.ok) {
      const data = await res.json();
      if (data.csrf) csrfToken = data.csrf;
      return { data, live: true };
    }
  } catch { /* static host or offline */ }
  try {
    const s = await fetch("/api/public/session", { credentials: "same-origin", cache: "no-store" });
    if (s.ok) csrfToken = (await s.json()).csrf || "";
  } catch { /* offline */ }
  const res = await fetch("./jobs.json");
  if (!res.ok) throw new Error("no job source reachable");
  return { data: await res.json(), live: false };
}

const normalize = (j) => {
  const remote = j.remote ?? /remote/i.test(j.location || "");
  return {
    ...j,
    blurb: j.blurb || "",
    city: "city" in j ? j.city : inferCity(j.location),
    remote,
    work_mode: j.work_mode || (remote ? "Remote" : "Unclear"),
    values: j.values || {},
    trust: j.trust || { score: 50, label: "unknown", signals: [], contacts: {} },
    report_count: j.report_count || 0,
    reports: j.reports || null,
  };
};

const download = (text, name) => {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/markdown" }));
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
};

let toastTimer;
function toast(msg) {
  let el = $("#toast");
  if (!el) {
    el = document.createElement("div");
    el.id = "toast";
    el.className = "toast";
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 1800);
}

async function copyText(text, okMsg) {
  try {
    await navigator.clipboard.writeText(text);
    toast(okMsg);
  } catch {
    toast("Could not copy — browser blocked clipboard access.");
  }
}

/** Prior sample docs — used to flash only the lines that change between jobs. */
let prevDocResume = "";
let prevDocCover = "";

function documentsPane(el, { job, prefs }) {
  const resume = buildResume(prefs.domains, job);
  const cover = buildCover(prefs.domains, job);
  const key = `${job?.id || ""}|${prefs.domains.join(",")}|${resume.adapted}`;
  if (el.dataset.key === key) return;
  el.dataset.key = key;

  const resumeBody = resumeHtml(resume, { prevText: prevDocResume });
  const coverBody = coverHtml(cover, { prevText: prevDocCover });
  const hadPrior = Boolean(prevDocResume);
  prevDocResume = resume.text;
  prevDocCover = cover.text;

  el.innerHTML = `<div class="downloads">
      <button type="button" class="btn ghost" data-dl="resume">Download resume</button>
      <button type="button" class="btn ghost" data-dl="cover">Download cover</button>
      <button type="button" class="btn ghost" data-dl="copy-resume">Copy resume</button>
      <button type="button" class="btn ghost" data-dl="copy-cover">Copy cover</button>
    </div>
    <p class="fine" id="docHint"></p>
    <details class="card" open><summary>Resume</summary><pre class="resume-body">${resumeBody}</pre></details>
    <details class="card"><summary>Cover letter</summary><pre class="resume-body">${coverBody}</pre></details>`;
  el.querySelector('[data-dl="resume"]').onclick = () => download(resume.text, "fidajo-sample-resume.md");
  el.querySelector('[data-dl="cover"]').onclick = () => download(cover.text, "fidajo-sample-cover.md");
  el.querySelector('[data-dl="copy-resume"]').onclick = () => copyText(resume.text, "Resume copied to clipboard.");
  el.querySelector('[data-dl="copy-cover"]').onclick = () => copyText(cover.text, "Cover letter copied to clipboard.");
  $("#docHint").textContent = job
    ? `Adapting toward ${job.title} @ ${job.company}.${hadPrior ? " Changed lines are highlighted." : ""}`
    : "General sample — sharpens as you pick interests and select a job.";

  // Pin the first changed line to the top of the resume scroll area (compare-friendly).
  if (hadPrior) {
    requestAnimationFrame(() => {
      const body = el.querySelector("details[open] .resume-body") || el.querySelector(".resume-body");
      const first = body?.querySelector(".r-flash");
      if (!body || !first) return;
      body.scrollTop = Math.max(0, first.offsetTop - 10);
    });
  }
}

function jobExtras(job, _detail, score) {
  const bits = [];
  if (score?.why?.length) {
    bits.push(`<div class="card"><h3>Why it fits</h3>
      <p>Fit ${score.excluded ? "—" : score.score}/99 from your Tailor answers.</p>
      <ul>${score.why.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></div>`);
  }
  const interestWhy = (score?.why || []).find((w) => w.startsWith("Interest overlap:"));
  if (interestWhy || (job.domains || []).length) {
    const haveKeys = interestWhy
      ? interestWhy.slice("Interest overlap:".length).split(",").map((s) => s.trim()).filter(Boolean)
      : [];
    const have = haveKeys.map((k) => labels[k] || k);
    const miss = (job.domains || []).filter((d) => !haveKeys.includes(d)).map((d) => labels[d] || d);
    bits.push(`<div class="card"><h3>Keywords</h3>
      <p><b>Matched:</b> ${esc(have.join(", ") || "–")}</p>
      <p><b>Also on posting:</b> ${esc(miss.slice(0, 6).join(", ") || "–")}</p></div>`);
  }
  return bits.join("");
}

async function sendReport(job, reason) {
  const reported = loadJson(REPORTED_KEY);
  if (reported[job.id]) {
    const err = new Error("You already reported this posting.");
    throw err;
  }
  const res = await fetch("/api/public/report", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
    },
    body: JSON.stringify({ job_id: job.id, url: job.url, reason }),
  });
  if (res.status === 409) {
    reported[job.id] = 1;
    saveJson(REPORTED_KEY, reported);
    throw new Error("You already reported this posting.");
  }
  if (res.status === 429) throw new Error("Too many reports — try again later.");
  if (res.status === 403) throw new Error("Report blocked (refresh the page and try again).");
  if (!res.ok) throw new Error("Could not send report");
  reported[job.id] = 1;
  saveJson(REPORTED_KEY, reported);
}

async function shareMailEvidence(job, evidence) {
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
}

async function retractMailEvidence(job, evidence) {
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
}

async function main() {
  let board = null;
  // Shared footer + footer (wording lives in notify.js COPY).
  mountSiteChrome({ getBoard: () => board });

  const boardEl = $("#board");
  const isBrowsePage = document.body?.dataset?.view === "browse";

  // Legacy SPA deep links on the landing page → real browse document.
  if (!isBrowsePage) {
    const params = new URLSearchParams(location.search);
    if (location.hash === "#browse" || params.has("q") || params.has("select") || params.has("mail")) {
      const keep = new URLSearchParams();
      for (const key of ["q", "select", "mail"]) {
        if (params.has(key)) keep.set(key, params.get(key));
      }
      const q = keep.toString();
      location.replace(q ? `browse.html?${q}` : "browse.html");
      return;
    }
  }

  async function mountDemoBoard() {
    if (!boardEl || board) return board;
    document.documentElement.classList.add("is-browsing");
    document.body.classList.add("is-browsing");
    try {
      const { data, live } = await loadCatalog();
      const jobs = (data.jobs || []).map(normalize);
      const marks = loadMarks();
      const viewed = loadJson(VIEWED_KEY);
      // Prefer server policy when present; always lock hide-avoided on the public demo.
      const policy = data.policy || {};
      board = await mountBoard(boardEl, {
        jobs,
        intel: data.intel || {},
        seed: {},
        prefix: "fidajo",
        lockHideAvoided: policy.hide_avoided !== false,
        note: live ? `${jobs.length} postings · Tailor re-ranks Fit in your browser`
          : `Offline snapshot · ${jobs.length} postings`,
        flaggedDomains: data.flagged_domains || {},
        marketPressure: data.marketPressure || {},
        companyPressure: data.companyPressure || {},
        marks: {
          get: (id) => marks[id],
          set(id, status) {
            if (status) marks[id] = { status, at: new Date().toISOString() };
            else delete marks[id];
            saveJson(MARKS_KEY, marks);
            // Anonymous apply/view pressure for the space chart (no PII).
            if (status === "applied") postActivity("apply", id);
          },
        },
        seen: {
          has: (id) => Boolean(viewed[id]),
          add(id) {
            if (!viewed[id]) postActivity("view", id);
            viewed[id] = 1;
            saveJson(VIEWED_KEY, viewed);
          },
        },
        report: sendReport,
        shareMailEvidence,
        retractMailEvidence,
        onBdsAttempt: postBdsAttempt,
        hasReported: (id) => Boolean(loadJson(REPORTED_KEY)[id]),
        notify: toast,
        extras: {
          resumeLabel: "Documents",
          resumePane: documentsPane,
          jobExtras,
        },
      });
      const q = new URLSearchParams(location.search).get("q");
      if (q) toast(`Browse filtered by “${q}” — see the count under Job listings`);
    } catch (err) {
      boardEl.innerHTML = `<p class="pane-empty">Could not load jobs: ${esc(err.message)}</p>`;
    }
    return board;
  }

  // Browse page mounts the board; landing keeps hero only.
  if (isBrowsePage) await mountDemoBoard();
}


const bdsPosted = new Set();

/** One note per stance per page load. The server also collapses repeats for 6 hours. */
function postBdsAttempt(tried) {
  if (tried !== "off" && tried !== "prefer") return;
  if (bdsPosted.has(tried) || !csrfToken) return;
  bdsPosted.add(tried);
  fetch("/api/public/bds-attempt", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken,
    },
    body: JSON.stringify({ tried }),
  }).catch(() => {});
}

/** Fire-and-forget seeker pressure for the space chart. */
function postActivity(kind, jobId) {
  if (!jobId || !csrfToken) return;
  fetch("/api/public/activity", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken,
    },
    body: JSON.stringify({ kind, job_id: jobId }),
  }).catch(() => {});
}

main();
