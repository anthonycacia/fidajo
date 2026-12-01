/**
 * Mock resume for the demo: a fictional, deliberately general candidate that
 * gets more specific as interests are chosen and again when a job is selected.
 * Ranking prefs (excludes, region, …) never appear on the resume.
 */

const BASE_SKILLS = [
  "Project coordination", "Written communication", "Stakeholder updates",
  "Research & synthesis", "Meeting facilitation", "Spreadsheet hygiene",
];

const FLAVOR = {
  software: ["Cross-functional contributor who clarifies requirements and helps teams ship reliable work.",
    ["Requirements writing", "Process documentation", "Tooling literacy", "QA mindset"],
    "Partnered with builders to clarify scope and keep delivery plans realistic."],
  security: ["Detail-oriented professional attentive to risk, access, and clear escalation paths.",
    ["Risk awareness", "Access hygiene", "Incident notes", "Policy literacy"],
    "Documented risks and follow-ups so issues did not get lost between teams."],
  climate: ["Mission-driven coordinator interested in climate and energy projects with public benefit.",
    ["Program tracking", "Grant / reporting literacy", "Field partner updates", "Impact notes"],
    "Tracked program milestones and partner updates for climate-focused initiatives."],
  public: ["Public-interest professional who prefers clear service outcomes over vanity metrics.",
    ["Community intake", "Accessibility awareness", "Plain-language writing", "Case tracking"],
    "Improved intake notes so residents and staff could follow next steps without jargon."],
  health: ["Careful communicator comfortable around sensitive information and care-adjacent workflows.",
    ["Privacy awareness", "Scheduling coordination", "Careful documentation", "Patient-facing clarity"],
    "Kept schedules and handoffs accurate in a setting where small errors mattered."],
  education: ["Educator-leaning coordinator who explains complex topics in plain language.",
    ["Curriculum support", "Workshop facilitation", "Mentoring", "Learning materials"],
    "Built simple guides that helped newcomers get productive faster."],
  data: ["Analytically minded professional who turns messy information into decisions others can use.",
    ["Data hygiene", "Spreadsheet modeling", "Clear charting", "Question framing"],
    "Turned raw trackers into weekly summaries leadership could act on."],
  design: ["Human-centered collaborator who clarifies problems before proposing solutions.",
    ["User interviews", "Wireframing", "Critique facilitation", "Accessibility basics"],
    "Ran lightweight research that changed what the team built next."],
  ops: ["Operations-minded coordinator who keeps owners, dates, and handoffs visible.",
    ["Program tracking", "Vendor coordination", "Runbook writing", "Escalation paths"],
    "Stabilized intake so work stopped bouncing between teams."],
  policy: ["Policy-aware communicator who translates requirements into practical next steps.",
    ["Requirements mapping", "Stakeholder briefs", "Risk registers", "Plain-language writing"],
    "Wrote briefs that helped non-lawyers follow compliance changes."],
  product: ["Customer-minded coordinator who turns feedback into clear priorities and next steps.",
    ["Roadmapping", "Prioritization", "User feedback synthesis", "Stakeholder alignment"],
    "Collected requests from several teams and turned them into a ranked, agreed list."],
  support: ["Patient, clear communicator who resolves issues and spots patterns in what customers ask.",
    ["Ticket triage", "De-escalation", "Knowledge-base writing", "Root-cause notes"],
    "Cut repeat questions by rewriting the help articles customers actually used."],
  sales: ["Relationship-builder who listens first and follows through on every commitment.",
    ["Discovery calls", "Pipeline tracking", "Proposal writing", "Follow-up discipline"],
    "Kept a tidy pipeline so handoffs to delivery teams were smooth."],
  marketing: ["Plain-spoken writer who matches the message to the audience and measures what lands.",
    ["Copywriting", "Campaign tracking", "Editorial calendars", "Audience research"],
    "Drafted and scheduled outreach that grew event sign-ups."],
  finance: ["Careful, numbers-minded professional who keeps records accurate and explainable.",
    ["Reconciliation", "Budget tracking", "Spreadsheet modeling", "Audit-ready records"],
    "Reconciled monthly accounts and flagged discrepancies before they compounded."],
  people: ["People-first coordinator who makes hiring and onboarding feel organized and fair.",
    ["Candidate scheduling", "Onboarding checklists", "Interview coordination", "Confidentiality"],
    "Streamlined onboarding so new hires had accounts and context on day one."],
  science: ["Methodical, curious contributor who documents work so others can reproduce it.",
    ["Lab notebook discipline", "Protocol writing", "Data collection", "Literature review"],
    "Kept clear protocols and records that let teammates repeat experiments."],
  hardware: ["Hands-on problem solver who likes understanding how physical systems fit together.",
    ["Technical documentation", "Test logging", "Vendor coordination", "Safety awareness"],
    "Tracked test results and vendor parts so builds stayed on schedule."],
  media: ["Story-driven creator who edits for clarity and works comfortably to deadline.",
    ["Editing", "Interviewing", "Content calendars", "Fact-checking"],
    "Edited and published weekly stories on a consistent schedule."],
  consumer: ["Customer-focused organizer who understands what shoppers notice and care about.",
    ["Inventory tracking", "Customer feedback", "Merchandising basics", "Order fulfillment"],
    "Kept stock and listings accurate during busy seasons."],
};

/** Extra skills implied by the selected job's title. */
const TITLE_SKILLS = [
  [/product|program|project/, ["Roadmapping", "Prioritization"]],
  [/analyst|research|data/, ["Research & synthesis", "Spreadsheet hygiene"]],
  [/manager|lead|director/, ["Stakeholder updates", "Meeting facilitation"]],
  [/writer|content|comm/, ["Written communication", "Plain-language writing"]],
  [/security|cyber|risk/, ["Risk awareness", "Policy literacy"]],
  [/teach|education|learn/, ["Workshop facilitation", "Mentoring"]],
  [/health|clinical|care/, ["Privacy awareness", "Careful documentation"]],
  [/climate|energy|sustain/, ["Program tracking", "Impact notes"]],
];

const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;");

export function buildResume(domains, job) {
  const flavors = domains.map((d) => FLAVOR[d]).filter(Boolean);
  const title = (job?.title || "").toLowerCase();
  const titleSkills = TITLE_SKILLS.filter(([re]) => re.test(title)).flatMap(([, s]) => s);
  const skills = [...new Set([...titleSkills, ...flavors.flatMap((f) => f[1]), ...BASE_SKILLS])].slice(0, 8);

  let summary = flavors[0]?.[0]
    || "Collaborative professional with experience coordinating projects, communicating across teams, and finishing work on deadline.";
  if (job) summary += ` Open to roles such as ${job.title} (${job.company}).`;

  const text = [
    "# Jordan Hale",
    "Sample candidate · not a real person",
    "jordan.hale@example.com · Open to relocate or remote",
    "",
    "## Summary",
    summary,
    "",
    "## Skills",
    skills.map((s) => `- ${s}`).join("\n"),
    "",
    "## Experience",
    "### Operations Coordinator — Harbor Collective (2021–present)",
    `- ${flavors[0]?.[2] || "Coordinated cross-team projects from intake through delivery."}`,
    `- ${job ? `Prepared concise notes for a ${job.title.toLowerCase()} conversation.` : "Wrote clear status updates for stakeholders outside my immediate team."}`,
    "- Kept shared trackers accurate so deadlines and owners stayed visible.",
    "",
    "### Program Assistant — Eastfield Community Org (2018–2021)",
    "- Supported program intake, scheduling, and follow-up communication.",
    "- Drafted plain-language summaries after workshops and partner meetings.",
    "",
    "## Education",
    "B.A. Liberal Studies — State University (2018)",
    "",
    "*(Full Fidajo selects bullets from your real resume — it does not invent facts.)*",
  ].join("\n");

  return { text, adapted: Boolean(domains.length || job) };
}

/** Short cover letter that adapts with the same interests / job as the resume. */
export function buildCover(domains, job) {
  const flavors = domains.map((d) => FLAVOR[d]).filter(Boolean);
  const role = job ? `${job.title} at ${job.company}` : "a role on your team";
  const hook = flavors[0]?.[0] || "I'm a collaborative professional who coordinates work clearly and finishes on deadline.";
  const text = [
    "Jordan Hale",
    "jordan.hale@example.com",
    "",
    `Dear hiring team${job?.company ? ` at ${job.company}` : ""},`,
    "",
    `I'm writing about ${role}. ${hook}`,
    "",
    flavors[0]?.[2]
      ? `Most recently: ${flavors[0][2]}`
      : "Most recently I coordinated cross-team projects from intake through delivery.",
    job ? `I'd welcome a conversation about how that experience maps to ${job.title}.` : "I'd welcome a conversation about how I could help.",
    "",
    "Thank you for your time,",
    "Jordan Hale",
    "",
    "*(Sample — Fidajo drafts covers from your real resume, never invents facts.)*",
  ].join("\n");
  return { text, adapted: Boolean(domains.length || job) };
}

/**
 * Escape markdown-ish resume text for <pre>. When prevText is set, lines that
 * changed vs the prior job get .r-flash so visitors can see the adaptation.
 */
export function resumeHtml({ text }, { prevText = "" } = {}) {
  const prevSet = prevText
    ? new Set(prevText.split("\n").filter((l) => l.trim()))
    : null;
  const prevLines = prevText ? prevText.split("\n") : null;

  return text.split("\n").map((line, i) => {
    let body = esc(line);
    if (/^# /.test(line)) body = `<span class="r-name">${esc(line)}</span>`;
    else if (/^## /.test(line)) body = `<span class="r-h">${esc(line)}</span>`;

    const changed = Boolean(prevSet) && Boolean(line.trim())
      && (prevLines[i] !== line || !prevSet.has(line));
    return changed ? `<span class="r-flash">${body}</span>` : body;
  }).join("\n");
}

/** Same line-diff highlighting for the sample cover letter. */
export function coverHtml({ text }, { prevText = "" } = {}) {
  return resumeHtml({ text }, { prevText });
}
