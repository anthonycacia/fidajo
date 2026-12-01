/**
 * Small helpers (no DOM access) shared by the private board and the public demo.
 *
 * Privacy boundary: everything under shared/ is served without authentication (the demo imports it),
 * so it may only contain presentation logic — no marks, documents, or private field mapping.
 * Exception: mailcheck.js may POST a domain string to /api/public/mail-check (never a message body).
 */

/** HTML-escape for text and attribute contexts. */
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
));

/** localStorage JSON helpers; a blocked or full store just means nothing persists. */
export const loadJson = (key) => {
  try { return JSON.parse(localStorage.getItem(key)) || {}; } catch { return {}; }
};
export const saveJson = (key, value) => {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage blocked or full */ }
};

/** Only http(s) links are ever rendered as hrefs: job feeds are untrusted input (blocks `javascript:` etc.). */
export const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "");

/** Trailing-edge debounce (used for search boxes so typing never re-renders per keystroke). */
export function debounce(fn, ms = 120) {
  let t;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}

/** 0-100 meter -> colour tone class. */
export const tone = (v) => (v >= 70 ? "hi" : v >= 40 ? "mid" : "lo");

/** Local calendar date as YYYY-MM-DD (matches the ISO `first_seen` prefix the pipeline writes). */
export const todayISO = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

/** True when a job was first seen today. */
export const isNewToday = (job) => (job.first_seen || "").startsWith(todayISO());

/** Whole days since a job was first seen (0 = today); null when unknown. Both dates parse as UTC midnight. */
export function ageDays(job) {
  const seen = Date.parse((job.first_seen || "").slice(0, 10));
  return Number.isNaN(seen) ? null : Math.max(0, Math.round((Date.parse(todayISO()) - seen) / 86400000));
}

/** Compact age for the "First seen" column: today, 3d, 2w, 4mo. */
export const ageLabel = (days) => (days === null ? "—" : days === 0 ? "today" : days < 14 ? `${days}d`
  : days < 60 ? `${Math.round(days / 7)}w` : `${Math.round(days / 30)}mo`);

/**
 * Triage marks. Keys match the DB values the private board stores; the demo keeps the same keys
 * in localStorage so both sides read and look identical.
 */
export const MARKS = {
  applied: { label: "Applied", cls: "applied", short: "Applied" },
  interested: { label: "Save for review", cls: "review", short: "Review" },
  not_interested: { label: "Block", cls: "blocked", short: "Block" },
};

/** The ✓ ★ ✕ ↺ button group for a table row; `current` is the active mark key (or falsy). */
export function triageHtml(current) {
  const on = (k) => (current === k ? " on" : "");
  return `<div class="triage" role="group" aria-label="Triage">
    <button type="button" class="mark-applied${on("applied")}" data-mark="applied" title="Applied" aria-label="Applied">✓</button>
    <button type="button" class="mark-review${on("interested")}" data-mark="interested" title="Save for review" aria-label="Save for review">★</button>
    <button type="button" class="mark-blocked${on("not_interested")}" data-mark="not_interested" title="Block" aria-label="Block">✕</button>
    <button type="button" class="mark-clear" data-mark="" title="Clear label" aria-label="Clear label">↺</button>
  </div>`;
}
