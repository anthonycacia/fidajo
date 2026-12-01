/**
 * Standalone email check — centered paste, then findings | highlighted email.
 * After analysis the page itself does not scroll; only the two result panes do.
 */
import {
  analyzeMail, domainSquat, highlightMessage, mailFindingsHtml, mailTopics, persistableMailSummary,
} from "/lib/mailcheck.js";
import { esc } from "/lib/lib.js";
import { mountSiteChrome } from "./notify.js";

const $ = (sel) => document.querySelector(sel);
const KEY = "fidajo_standalone_mail_v1";
let csrfToken = "";
let catalogJobs = [];
let scanTimer = 0;
let latestEvidence = null;
let activeTopic = null;
let expandedTopic = null;
let sourceText = "";
let resultsReady = false;
let editMode = false; // after "Edit pasted email" — don't auto-reopen results until Check / See analysis

/** Short canned pastes so visitors can try the checker without a real inbox. */
const SAMPLES = {
  fee: `From: hr@talent-desk.mailer.example
To: you@example.com
Subject: Immediate start — processing fee

Hi there,

You have been selected for a remote analyst role. To unlock onboarding, send a wire transfer for the $45 processing fee in the next 2 hours:
http://vsoft-careers.example/pay

— HR Team`,
  lookalike: `From: "VSoft Consulting Recruiting" <recruiting@vsoft-careers.example>
Reply-To: desk@secure-mail.example
To: you@example.com
Subject: Offer packet — verify your identity

Dear candidate,

Please verify your identity today. Send your SSN and a photo of your ID, or open:
https://vsoft-careers.example/login/verify

Regards,
Talent Acquisition`,
  clean: `From: jordan.lee@vsoftconsulting.com
To: you@example.com
Subject: Following up on your application

Hi,

Thanks for applying to the systems engineer role at VSoft Consulting. Are you free Thursday 2–3pm ET for a 30-minute screen? No preparation needed — happy to answer questions about the team.

Best,
Jordan Lee
Recruiting | VSoft Consulting
https://www.vsoftconsulting.com`,
};

function loadHistory() {
  try {
    const parsed = JSON.parse(localStorage.getItem(KEY));
    const rows = Array.isArray(parsed) ? parsed : [];
    const safe = rows.map(persistableMailSummary).filter(Boolean).slice(0, 8);
    // One-time migration removes previews/quotes left by older releases.
    if (JSON.stringify(rows) !== JSON.stringify(safe)) {
      localStorage.setItem(KEY, JSON.stringify(safe));
    }
    return safe;
  } catch {
    // Corrupt legacy data cannot be safely classified; remove it rather than retain message text.
    try { localStorage.removeItem(KEY); } catch { /* blocked */ }
    return [];
  }
}
function saveHistory(rows) {
  const safe = rows.map(persistableMailSummary).filter(Boolean).slice(0, 8);
  try { localStorage.setItem(KEY, JSON.stringify(safe)); } catch { /* blocked */ }
}

async function ensureSession() {
  if (csrfToken) return;
  try {
    const res = await fetch("/api/public/session", { credentials: "same-origin", cache: "no-store" });
    if (res.ok) csrfToken = (await res.json()).csrf || "";
  } catch { /* offline */ }
}

async function loadCatalog() {
  if (catalogJobs.length) return catalogJobs;
  try {
    const res = await fetch("/api/public/jobs", { credentials: "same-origin" });
    if (res.ok) {
      const data = await res.json();
      if (data.csrf) csrfToken = data.csrf;
      catalogJobs = data.jobs || [];
      return catalogJobs;
    }
  } catch { /* fall through */ }
  try {
    const res = await fetch("./jobs.json");
    if (res.ok) catalogJobs = (await res.json()).jobs || [];
  } catch { /* offline */ }
  return catalogJobs;
}

const compact = (s) => String(s || "").toLowerCase().replace(/[^a-z0-9]/g, "");

function matchJobs(evidence, company) {
  const domain = (evidence.domain || "").toLowerCase();
  const needle = compact(company || evidence.company || "");
  const out = [];
  for (const j of catalogJobs) {
    let score = 0;
    if (needle && compact(j.company).includes(needle)) score += 3;
    if (needle && compact(j.company) === needle) score += 2;
    let host = "";
    try { host = new URL(j.url || "").hostname.replace(/^www\./i, "").toLowerCase(); } catch { /* */ }
    const known = [...(j.trust?.contacts?.domains || []), host].filter(Boolean).map((d) => d.toLowerCase());
    if (domain && known.some((h) => h === domain || h.endsWith(`.${domain}`) || domain.endsWith(`.${h}`))) score += 4;
    if (domainSquat(j.company, domain, known).suspect) score += 2;
    if (score >= 2) out.push({ job: j, score });
  }
  return out.sort((a, b) => b.score - a.score).slice(0, 5);
}

function activeFinding(evidence) {
  if (!evidence) return null;
  const topics = mailTopics(evidence);
  return topics.find((t) => t.key === activeTopic)
    || topics.find((t) => t.state === "fail")
    || topics.find((t) => t.state === "warn")
    || null;
}

/** Results vs paste stage — document scroll stays locked; only pane innards scroll. */
function setMailResults(on) {
  document.documentElement.classList.toggle("mail-results", on);
  document.body.classList.toggle("mail-results", on);
}

function showResultsStage() {
  const stage = $("#resultsStage");
  if (!stage) return;
  editMode = false;
  stage.hidden = false;
  resultsReady = true;
  $("#seeAnalysis").hidden = true;
  setMailResults(true);
  window.scrollTo(0, 0);
}

function hideResultsForEdit() {
  editMode = true;
  const stage = $("#resultsStage");
  if (stage) stage.hidden = true;
  setMailResults(false); // back to centered paste; still no page scroll
  $("#seeAnalysis").hidden = !latestEvidence || latestEvidence.id === "pending";
  window.scrollTo(0, 0);
  $("#paste")?.focus({ preventScroll: true });
}

function paintView({ scrollHit = true } = {}) {
  const active = latestEvidence ? activeFinding(latestEvidence) : null;
  $("#mailView").innerHTML = highlightMessage(sourceText, active);
  if (!scrollHit) return;
  requestAnimationFrame(() => {
    const hit = $("#mailHit");
    const pane = $("#mailView");
    if (hit && pane) hit.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "nearest" });
  });
}

function paintFindings(evidence) {
  latestEvidence = evidence;
  $("#findingsBody").innerHTML = mailFindingsHtml(evidence, { activeTopic, expandedTopic });
  const next = $("#nextSteps");
  if (!evidence || evidence.id === "pending") {
    next.hidden = true;
    next.innerHTML = "";
    return;
  }
  const company = $("#company").value.trim() || evidence.company || "";
  const matches = matchJobs(evidence, company);
  const domain = (evidence.domain || "").toLowerCase();
  // Only enable browse search when we actually extracted a sender domain (or typed company).
  const canSearch = Boolean(domain || company);
  const q = domain || company;
  const searchHref = canSearch ? `browse.html?q=${encodeURIComponent(q)}` : "";
  next.hidden = false;
  next.innerHTML = `
    <p class="fine">Optional next step</p>
    <p class="mail-actions">
      ${canSearch
    ? `<a class="btn ghost" id="searchSender" href="${esc(searchHref)}">Search jobs from ${esc(q)}</a>`
    : `<button type="button" class="btn ghost" id="searchSender" disabled title="No sender domain or company found in this paste">Search jobs from this sender</button>`}
    </p>
    ${!canSearch ? `<p class="fine">Paste headers that include a From: address, or type the company above, to search the board.</p>` : ""}
    ${matches.length
    ? `<p class="fine">${matches.length} possible match${matches.length === 1 ? "" : "es"} in the catalog:</p>
        <ul class="mail-match-list">${matches.map(({ job }) =>
    `<li><button type="button" class="btn ghost" data-attach-job="${esc(job.id)}">Attach to ${esc(job.company)} — ${esc(job.title)}</button></li>`).join("")}</ul>`
    : canSearch ? `<p class="fine">No catalog jobs clearly matched ${esc(q)} yet — the search link still opens Browse filtered by that term.</p>` : ""}`;
}

function paint(evidence, { scrollHit = true } = {}) {
  if (evidence && evidence.id !== "pending") showResultsStage();
  paintFindings(evidence);
  paintView({ scrollHit });
}

async function runCheck(text) {
  const raw = String(text || "");
  sourceText = raw;
  if (raw.trim().length < 12) {
    latestEvidence = null;
    activeTopic = null;
    expandedTopic = null;
    resultsReady = false;
    $("#resultsStage").hidden = true;
    $("#seeAnalysis").hidden = true;
    setMailResults(false);
    $("#mailView").innerHTML = `<p class="fine">Your pasted email will appear here.</p>`;
    $("#findingsBody").innerHTML = mailFindingsHtml(null);
    $("#nextSteps").hidden = true;
    return;
  }
  showResultsStage();
  $("#findingsBody").innerHTML = `<p class="fine" style="padding:1rem;text-align:center">Checking…</p>`;
  paintView({ scrollHit: false });
  await loadCatalog();
  const evidence = await analyzeMail(raw, {
    company: $("#company").value.trim(),
    onProgress(partial) { paint(partial, { scrollHit: false }); },
  });
  const history = loadHistory().filter((e) => e.id !== evidence.id);
  saveHistory([evidence, ...history]);
  // Do not copy inferred From/Subject names into "expected company" — that field is user intent only.
  const topics = mailTopics(evidence);
  activeTopic = topics.find((t) => t.state === "fail")?.key
    || topics.find((t) => t.state === "warn")?.key
    || topics.find((t) => t.state === "pass")?.key
    || null;
  expandedTopic = null;
  paint(evidence, { scrollHit: true });
  showResultsStage();
}

function scheduleAutoScan() {
  clearTimeout(scanTimer);
  // While editing after a prior analysis, wait for Check / See analysis — don't yank the page.
  if (editMode) return;
  scanTimer = setTimeout(() => {
    if ($("#paste").value.trim().length >= 40) runCheck($("#paste").value);
  }, 500);
}

function bind() {
  // Purge message-derived fields persisted by releases before the bounded-summary format.
  loadHistory();
  $("#findingsBody").innerHTML = mailFindingsHtml(null);

  $("#scanBtn").addEventListener("click", () => runCheck($("#paste").value));
  $("#backToInput")?.addEventListener("click", () => hideResultsForEdit());
  $("#seeAnalysis")?.addEventListener("click", () => {
    if (!latestEvidence || latestEvidence.id === "pending") return;
    paint(latestEvidence, { scrollHit: true });
    showResultsStage();
  });
  $("#mailExamples")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-sample]");
    if (!btn) return;
    const text = SAMPLES[btn.dataset.sample];
    if (!text) return;
    editMode = false;
    // Samples must not invent an "expected company" — that check stays N/A until the user types one.
    $("#company").value = "";
    $("#paste").value = text;
    runCheck(text);
  });
  $("#paste").addEventListener("paste", () => {
    setTimeout(() => runCheck($("#paste").value), 0);
  });
  $("#paste").addEventListener("input", () => {
    sourceText = $("#paste").value;
    // Editing while results are hidden — do not re-open the locked stage until Check / See analysis.
    if (!$("#resultsStage").hidden) paintView({ scrollHit: false });
    scheduleAutoScan();
  });
  $("#file").addEventListener("change", async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    try {
      const text = await f.text();
      $("#paste").value = text;
      await runCheck(text);
    } finally { e.target.value = ""; }
  });
  $("#clearBtn").addEventListener("click", () => {
    $("#paste").value = "";
    sourceText = "";
    latestEvidence = null;
    activeTopic = null;
    expandedTopic = null;
    resultsReady = false;
    editMode = false;
    saveHistory([]);
    $("#resultsStage").hidden = true;
    $("#seeAnalysis").hidden = true;
    setMailResults(false);
    $("#mailView").innerHTML = `<p class="fine">Your pasted email will appear here.</p>`;
    $("#findingsBody").innerHTML = mailFindingsHtml(null);
    $("#nextSteps").hidden = true;
  });

  $("#findings").addEventListener("click", (e) => {
    // Details button: toggle technical dropdown only (does not change highlight).
    const learn = e.target.closest("[data-mail-learn]");
    if (learn && latestEvidence) {
      e.preventDefault();
      const key = learn.dataset.mailLearn;
      expandedTopic = expandedTopic === key ? null : key;
      paintFindings(latestEvidence);
      return;
    }
    // Row body: highlight in the read-only email; close any open Details panel.
    const topicBtn = e.target.closest("[data-mail-topic]");
    if (topicBtn && latestEvidence) {
      if (topicBtn.disabled) return;
      activeTopic = topicBtn.dataset.mailTopic;
      expandedTopic = null;
      paint(latestEvidence, { scrollHit: true });
      return;
    }
    const attach = e.target.closest("[data-attach-job]");
    if (!attach) return;
    const evidence = latestEvidence || loadHistory()[0];
    if (!evidence) return;
    try {
      sessionStorage.setItem("fidajo_mail_handoff", JSON.stringify({
        jobId: attach.dataset.attachJob,
        evidence,
      }));
    } catch { /* blocked */ }
    location.href = `browse.html?select=${encodeURIComponent(attach.dataset.attachJob)}&mail=1`;
  });

  try {
    const params = new URLSearchParams(location.search);
    if (params.get("company")) $("#company").value = params.get("company");
  } catch { /* ignore */ }

  mountSiteChrome();
  ensureSession();
  loadCatalog();
}

bind();
