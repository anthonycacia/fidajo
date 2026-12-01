/**
 * Prepare page — mail-style input → results with live resume preview + downloads.
 * body[data-prepare="live"] talks to /api/prepare (SSE).
 * body[data-prepare="demo"] walks through master-template → bullet pick → adapted docs
 * (client-only; never hits prepare APIs).
 */
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => [...document.querySelectorAll(sel)];
const mode = document.body?.dataset?.prepare || "demo";
const LIVE = mode === "live";

/** Fictional demo persona — not a real person; keep public samples free of private OPSEC. */
const DEMO_PERSONA = {
  name: "Samira Okonkwo",
  email: "samira.okonkwo@example.com",
  phone: "(555) 014-8831",
  city: "Austin, TX",
  title: "Operations Coordinator",
  company: "Brightleaf Civic",
  location: "Remote (US)",
};

const DEMO_JD = `${DEMO_PERSONA.title}
${DEMO_PERSONA.company}
${DEMO_PERSONA.location}

We need a coordinator who keeps program intake clear, partners across teams, and finishes work without inventing busywork.

Responsibilities:
- Own intake trackers so owners, dates, and next steps stay visible
- Write plain-language updates for partners outside the core team
- Facilitate lightweight planning sessions and capture decisions
- Prefer practical process over tool sprawl

Requirements:
- 3+ years coordinating projects or programs
- Comfortable with spreadsheets, written status, and stakeholder follow-up
- Clear communication with people who are not in the same specialty
`;

/** Master-template bullets: some fit this job, some are left unused on purpose. */
const DEMO_MASTER_PICKS = [
  {
    role: "Operations Coordinator · Riverbend Programs",
    text: "Stabilized intake so work stopped bouncing between three partner teams",
    pick: true,
    why: "Matches “own intake trackers”",
  },
  {
    role: "Operations Coordinator · Riverbend Programs",
    text: "Built a shared tracker for owners, dates, and next actions used weekly by leadership",
    pick: true,
    why: "Matches owners / dates / next steps",
  },
  {
    role: "Operations Coordinator · Riverbend Programs",
    text: "Wrote plain-language summaries after workshops so non-specialists could follow decisions",
    pick: true,
    why: "Matches plain-language partner updates",
  },
  {
    role: "Operations Coordinator · Riverbend Programs",
    text: "Organized the annual staff picnic and ordered branded water bottles",
    pick: false,
    why: "Not relevant to this posting",
  },
  {
    role: "Program Assistant · Eastfield Community Org",
    text: "Supported scheduling, follow-up notes, and partner communication",
    pick: true,
    why: "Supports stakeholder follow-up",
  },
  {
    role: "Program Assistant · Eastfield Community Org",
    text: "Kept shared calendars and checklists accurate during busy seasons",
    pick: false,
    why: "Weaker fit than intake / tracker bullets — left in master",
  },
  {
    role: "Program Assistant · Eastfield Community Org",
    text: "Restocked the supply closet and labeled storage bins by quarter",
    pick: false,
    why: "Admin busywork — not selected",
  },
];

function demoResumeOut() {
  const picked = DEMO_MASTER_PICKS.filter((b) => b.pick);
  const byRole = new Map();
  for (const b of picked) {
    if (!byRole.has(b.role)) byRole.set(b.role, []);
    byRole.get(b.role).push(b.text);
  }
  const exp = [...byRole.entries()].map(([role, bullets]) => {
    const [title, company] = role.split(" · ");
    return `**${title}** | ${company}\n${bullets.map((t) => `- ${t}`).join("\n")}`;
  }).join("\n\n");

  return `# ${DEMO_PERSONA.name}
Coordinator focused on clear intake and partner updates

${DEMO_PERSONA.city} | ${DEMO_PERSONA.phone} | ${DEMO_PERSONA.email}

## Professional Summary
Operations coordinator who keeps intake, owners, and next steps visible — a fit for ${DEMO_PERSONA.title} work at ${DEMO_PERSONA.company}.

## Professional Experience
${exp}

## Skills
- **Coordination:** intake, owners, deadlines, handoffs
- **Communication:** plain-language writing, stakeholder updates
- **Tools:** spreadsheets, shared trackers, facilitation notes

*(Adapted from the master template — unused bullets stay in the master, not invented.)*
`;
}

function demoCover() {
  return `# ${DEMO_PERSONA.name}
${DEMO_PERSONA.email} | ${DEMO_PERSONA.phone}

I am applying for the ${DEMO_PERSONA.title} role at ${DEMO_PERSONA.company}. At Riverbend Programs I stabilized intake across partner teams and kept owners and next steps visible, which matches your need for practical coordination without tool sprawl.

I am comfortable writing updates for people outside my immediate team and facilitating short planning sessions that end with clear decisions. I would welcome a conversation about how I can help ${DEMO_PERSONA.company} keep programs moving with less friction.`;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

function fmtBytes(n) {
  if (!Number.isFinite(n) || n < 0) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

let smoothTimer = 0;
let shownPct = 0;
let targetPct = 0;
let demoJobLoaded = false;
let activeTab = "resume";
let docs = { resume: "", cover: "" };
let typeTimer = 0;
let typeToken = 0;

function selectedFormats() {
  const boxes = $$('input[name="formats"]:checked');
  const picked = boxes.map((el) => el.value);
  return picked.length ? picked : ["docx", "pdf"];
}

function setPct(pct, msg) {
  if (Number.isFinite(pct) && pct >= 0) targetPct = Math.max(targetPct, pct);
  const bar = $("#prepBar");
  const label = $("#prepPct");
  const status = $("#status");
  if (msg && status) {
    status.textContent = msg;
    status.className = "prepare-status";
  }
  if (!smoothTimer) {
    smoothTimer = window.setInterval(() => {
      if (shownPct < targetPct) shownPct = Math.min(targetPct, shownPct + 0.4);
      else if (shownPct < targetPct + 8 && targetPct < 100 && targetPct >= 20) {
        shownPct = Math.min(targetPct + 8, shownPct + 0.08);
      }
      if (bar) bar.style.width = `${Math.min(100, shownPct)}%`;
      if (label) label.textContent = `${Math.round(Math.min(100, shownPct))}%`;
      if (shownPct >= 100 && targetPct >= 100) {
        window.clearInterval(smoothTimer);
        smoothTimer = 0;
      }
    }, 200);
  }
}

function setStage(results) {
  document.body.classList.toggle("prepare-results", results);
  const input = $("#inputStage");
  const out = $("#resultsStage");
  if (input) input.hidden = results;
  if (out) out.hidden = !results;
}

function syncTabs() {
  $$(".prepare-tab").forEach((btn) => {
    const on = btn.dataset.tab === activeTab;
    btn.classList.toggle("is-active", on);
    btn.setAttribute("aria-selected", on ? "true" : "false");
  });
}

function stopTyping() {
  if (typeTimer) {
    window.clearTimeout(typeTimer);
    typeTimer = 0;
  }
  typeToken += 1;
}

/** Typewriter into the preview pane when text arrives; tab switches show instantly. */
function typeIntoPreview(text, { animate = true } = {}) {
  const pre = $("#livePreview");
  if (!pre) return;
  stopTyping();
  const full = text || "";
  if (!animate || !full) {
    pre.textContent = full || "Waiting…";
    pre.classList.remove("is-typing");
    return;
  }
  const token = typeToken;
  pre.textContent = "";
  pre.classList.add("is-typing");
  let i = 0;
  const chunk = Math.max(2, Math.ceil(full.length / 90));
  const step = () => {
    if (token !== typeToken) return;
    i = Math.min(full.length, i + chunk);
    pre.textContent = full.slice(0, i);
    pre.parentElement?.scrollTo?.({ top: pre.parentElement.scrollHeight });
    if (i < full.length) typeTimer = window.setTimeout(step, 18);
    else {
      pre.classList.remove("is-typing");
      typeTimer = 0;
    }
  };
  step();
}

function showTab(kind, { animate = false } = {}) {
  activeTab = kind === "cover" ? "cover" : "resume";
  syncTabs();
  typeIntoPreview(docs[activeTab] || "", { animate });
}

function setDoc(kind, text, { animate = true } = {}) {
  const key = kind === "cover" ? "cover" : "resume";
  docs[key] = text || "";
  showTab(key, { animate });
}

function paintDownloads(id, files, { demo = false } = {}) {
  const el = $("#downloads");
  if (!el) return;
  const groups = [
    { label: "resume", prefix: "resume." },
    { label: "cover_letter", prefix: "cover_letter." },
  ];
  const parts = [];
  for (const g of groups) {
    const matches = files
      .filter((n) => n.startsWith(g.prefix))
      .sort((a, b) => a.localeCompare(b));
    if (!matches.length) continue;
    const links = matches.map((n) => {
      const ext = n.slice(n.lastIndexOf("."));
      if (demo) {
        const body = g.label === "cover_letter" ? demoCover() : demoResumeOut();
        const blob = new Blob([body], { type: "text/plain;charset=utf-8" });
        const href = URL.createObjectURL(blob);
        return `<a class="prepare-dl-ext" download="${esc(g.label)}.txt" href="${href}">${esc(ext)}</a>`;
      }
      return `<a class="prepare-dl-ext" href="/api/prepare/${encodeURIComponent(id)}/file/${encodeURIComponent(n)}">${esc(ext)}</a>`;
    }).join("");
    parts.push(`<span class="prepare-dl-group"><span class="prepare-dl-name">${esc(g.label)}</span>${links}</span>`);
  }
  el.innerHTML = parts.length
    ? parts.join("")
    : `<span class="fine">No downloadable files yet.</span>`;
}

function paintMeta(data) {
  const meta = $("#meta");
  if (!meta) return;
  const bits = [
    `${data.title || ""} · ${data.company || ""}`,
    data.fit_score != null ? `Fit ${data.fit_score}` : null,
    data.secs != null ? `${data.secs}s` : null,
    data.formats?.length ? data.formats.map((f) => `.${f}`).join(" ") : null,
  ].filter(Boolean);
  meta.textContent = bits.join(" — ");
  if (data.fit_rationale) meta.textContent += `\n${data.fit_rationale}`;
}

function setUploadStatus(file) {
  const el = $("#resumeName");
  if (!el) return;
  el.classList.remove("is-ready", "is-error", "is-empty");
  if (!LIVE) {
    el.classList.add("is-ready");
    el.innerHTML = `<strong>${esc(DEMO_PERSONA.name)}</strong> — sample master resume (sample — always loaded here)`;
    return;
  }
  if (!file) {
    el.classList.add("is-empty");
    el.innerHTML = "No resume uploaded — will use your <strong>master resume</strong>. Optional override: .docx, .pdf, .yaml, .md, .txt";
    return;
  }
  const size = file.size != null ? ` · ${fmtBytes(file.size)}` : "";
  el.classList.add("is-ready");
  el.innerHTML = `<span class="prepare-upload-chip">Override</span> <strong>${esc(file.name)}</strong>${esc(size)} — will adapt from this upload instead of the on-disk master`;
}

function setJobStatus(ready, msg) {
  const el = $("#jobStatus");
  if (!el) return;
  el.classList.remove("is-ready", "is-error", "is-empty");
  if (ready) {
    el.classList.add("is-ready");
    el.innerHTML = msg || `<span class="prepare-upload-chip">Job ready</span> Sample posting for <strong>${esc(DEMO_PERSONA.company)}</strong>`;
  } else if (msg) {
    el.classList.add("is-error");
    el.textContent = msg;
  } else {
    el.classList.add("is-empty");
    el.innerHTML = "No sample job loaded yet — use <strong>Load sample job</strong>.";
  }
}

/** Render master → pick / skip list; optionally reveal items one-by-one. */
function paintPickList(items, { reveal = items.length } = {}) {
  const el = $("#pickList");
  if (!el) return;
  const shown = items.slice(0, reveal);
  el.innerHTML = shown.map((b) => {
    const cls = b.pick ? "is-pick" : "is-skip";
    const mark = b.pick ? "Kept" : "Left in master";
    return `<li class="prepare-pick ${cls}">
      <span class="prepare-pick-mark">${mark}</span>
      <span class="prepare-pick-body">
        <span class="prepare-pick-role">${esc(b.role)}</span>
        <span class="prepare-pick-text">${esc(b.text)}</span>
        <span class="prepare-pick-why">${esc(b.why)}</span>
      </span>
    </li>`;
  }).join("");
  const last = el.querySelector("li:last-child");
  last?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

function resetRunUi() {
  shownPct = 0;
  targetPct = 0;
  if (smoothTimer) {
    window.clearInterval(smoothTimer);
    smoothTimer = 0;
  }
  stopTyping();
  docs = { resume: "", cover: "" };
  activeTab = "resume";
  syncTabs();
  setStage(true);
  if ($("#downloads")) $("#downloads").innerHTML = "";
  if ($("#meta")) $("#meta").textContent = "";
  if ($("#pickList")) $("#pickList").innerHTML = "";
  typeIntoPreview("Waiting…", { animate: false });
}

async function runDemoPrepare() {
  const jd = $("#jd")?.value.trim() || "";
  if (!demoJobLoaded || jd.length < 80) {
    setJobStatus(false, "Load a sample job first, then click Adapt for this job.");
    return;
  }

  const formats = selectedFormats();
  resetRunUi();
  if ($("#runBtn")) $("#runBtn").disabled = true;
  if ($("#demoLoadBtn")) $("#demoLoadBtn").disabled = true;

  const hint = $("#uploadHint");
  if (hint) {
    hint.textContent = "Selecting bullets from the master template for this job…";
  }

  try {
    setPct(2, "Starting from master template…");
    await sleep(450);
    setPct(12, "Reading sample master resume…");
    await sleep(500);
    setPct(22, "Matching job needs to master bullets…");

    // Reveal picks one-by-one so visitors see selection, not wholesale rewrite.
    for (let i = 1; i <= DEMO_MASTER_PICKS.length; i += 1) {
      paintPickList(DEMO_MASTER_PICKS, { reveal: i });
      const cur = DEMO_MASTER_PICKS[i - 1];
      setPct(22 + Math.round((i / DEMO_MASTER_PICKS.length) * 28),
        cur.pick ? `Keeping: ${cur.text.slice(0, 48)}…` : `Leaving in master: ${cur.text.slice(0, 42)}…`);
      await sleep(420);
    }
    const kept = DEMO_MASTER_PICKS.filter((b) => b.pick).length;
    const skipped = DEMO_MASTER_PICKS.length - kept;
    if (hint) {
      hint.textContent = `Kept ${kept} bullets for this job · left ${skipped} in the master unused.`;
    }

    setPct(55, `Drafting adapted resume (.${formats.join(", .")})…`);
    await sleep(500);
    setDoc("resume", demoResumeOut(), { animate: true });
    setPct(62, "Adapted resume ready — built from selected master bullets");
    await sleep(600);

    setPct(72, "Writing cover letter from the same picks…");
    await sleep(550);
    setDoc("cover", demoCover(), { animate: true });
    setPct(85, "Cover letter ready");
    await sleep(400);

    setPct(92, `Writing downloads (.${formats.join(", .")})…`);
    await sleep(400);
    targetPct = 100;
    shownPct = 100;
    setPct(100, "Done — adapted sample files below.");
    if ($("#status")) $("#status").className = "prepare-status ok";
    paintMeta({
      title: $("#title")?.value || DEMO_PERSONA.title,
      company: $("#company")?.value || DEMO_PERSONA.company,
      fit_score: 86,
      secs: 5,
      formats,
      fit_rationale: `Selected ${kept} of ${DEMO_MASTER_PICKS.length} master bullets for this posting. Sample only — your real master stays private.`,
    });
    paintDownloads("demo", formats.flatMap((f) => [`resume.${f}`, `cover_letter.${f}`]), { demo: true });
    showTab("resume", { animate: false });
  } finally {
    if ($("#runBtn")) $("#runBtn").disabled = false;
    if ($("#demoLoadBtn")) $("#demoLoadBtn").disabled = false;
  }
}

async function runPrepare() {
  if (!LIVE) {
    await runDemoPrepare();
    return;
  }
  const jd = $("#jd")?.value.trim() || "";
  if (jd.length < 80) {
    const row = $("#resumeName");
    if (row) {
      row.classList.add("is-error");
      row.textContent = "Paste a fuller job description (about 80+ characters) first.";
    }
    return;
  }
  const formats = selectedFormats();
  if (!formats.length) {
    const row = $("#resumeName");
    if (row) {
      row.classList.add("is-error");
      row.textContent = "Select at least one output extension (.docx, .pdf, or .md).";
    }
    return;
  }

  resetRunUi();
  setPct(2, "Starting…");
  if ($("#runBtn")) $("#runBtn").disabled = true;

  const fd = new FormData();
  fd.set("jd_text", jd);
  fd.set("title", $("#title")?.value.trim() || "");
  fd.set("company", $("#company")?.value.trim() || "");
  fd.set("location", $("#location")?.value.trim() || "");
  for (const f of formats) fd.append("formats", f);
  const file = $("#resumeFile")?.files?.[0];
  if (file) fd.set("resume", file, file.name);

  try {
    const res = await fetch("/api/prepare", { method: "POST", body: fd, credentials: "same-origin" });
    if (!res.ok || !res.body) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.error || `Prepare failed (${res.status})`);
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const chunks = buf.split("\n\n");
      buf = chunks.pop() || "";
      for (const chunk of chunks) {
        let event = "message";
        let data = "";
        for (const line of chunk.split("\n")) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) data += line.slice(5).trim();
        }
        if (!data) continue;
        const payload = JSON.parse(data);
        if (event === "progress") setPct(payload.pct, payload.msg);
        else if (event === "preview") {
          setPct(payload.pct, payload.msg);
          if (payload.preview?.text) setDoc(payload.preview.kind || "resume", payload.preview.text, { animate: true });
        } else if (event === "done") {
          targetPct = 100;
          shownPct = 100;
          setPct(100, "Done — download below.");
          if ($("#status")) $("#status").className = "prepare-status ok";
          paintMeta(payload);
          paintDownloads(payload.id, payload.files || []);
          for (const d of payload.docs || []) {
            if (/resume/i.test(d.title) && d.text) docs.resume = d.text;
            if (/cover/i.test(d.title) && d.text) docs.cover = d.text;
          }
          showTab(activeTab, { animate: false });
        } else if (event === "error") {
          throw new Error(payload.error || "Prepare failed.");
        }
      }
    }
  } catch (err) {
    if ($("#status")) {
      $("#status").textContent = err.message || "Prepare failed.";
      $("#status").className = "prepare-status err";
    }
  } finally {
    if ($("#runBtn")) $("#runBtn").disabled = false;
  }
}

function loadSampleJob() {
  demoJobLoaded = true;
  if ($("#title")) $("#title").value = DEMO_PERSONA.title;
  if ($("#company")) $("#company").value = DEMO_PERSONA.company;
  if ($("#location")) $("#location").value = DEMO_PERSONA.location;
  if ($("#jd")) $("#jd").value = DEMO_JD;
  setJobStatus(true);
  setUploadStatus(null);
}

function wire() {
  $("#prepareForm")?.addEventListener("submit", (e) => {
    e.preventDefault();
    runPrepare();
  });
  $("#clearBtn")?.addEventListener("click", () => {
    if (!LIVE) {
      if ($("#title")) $("#title").value = "";
      if ($("#company")) $("#company").value = "";
      if ($("#location")) $("#location").value = "";
      if ($("#jd")) $("#jd").value = "";
      demoJobLoaded = false;
      setJobStatus(false);
      setUploadStatus(null);
      setStage(false);
      return;
    }
    $("#prepareForm")?.reset();
    $$('input[name="formats"]').forEach((el) => {
      el.checked = el.value === "docx" || el.value === "pdf";
    });
    setUploadStatus(null);
    setStage(false);
  });
  $("#backToInput")?.addEventListener("click", () => setStage(false));
  $("#resumeFile")?.addEventListener("change", () => {
    setUploadStatus($("#resumeFile")?.files?.[0] || null);
  });
  $("#demoLoadBtn")?.addEventListener("click", () => loadSampleJob());
  $$(".prepare-tab").forEach((btn) => {
    btn.addEventListener("click", () => showTab(btn.dataset.tab, { animate: false }));
  });

  setUploadStatus($("#resumeFile")?.files?.[0] || null);
  if (!LIVE) setJobStatus(false);
}

wire();
