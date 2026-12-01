/**
 * Shared site chrome for Fidajo — footer only (no signup; beta is closed).
 *
 *   <div id="site-footer"></div>
 *   import { mountSiteChrome } from "./notify.js";
 *   mountSiteChrome();
 *
 * Live copyright / source URL come from /api/public/session (VPS .env overrides).
 * Do not put a personal legal name in this file — that belongs in untracked .env.
 */
const $ = (sel) => document.querySelector(sel);

export const COPY = {
  tagline: "fiducia + trabajo. Open source",
  copyright: "© 2026 Fidajo. All rights reserved.",
  sourceUrl: "https://github.com/anthonycacia/fidajo",
};

/** Footer HTML (no waitlist / signup modal). */
export function buildSiteChromeHtml(copy = COPY) {
  return `
<footer class="foot" role="contentinfo" id="siteFoot">
  <div class="foot-row foot-row-solo">
    <div class="foot-center">
      <p>
        <strong>Fidajo</strong> <span class="pronounce">(fee-DAH-ho)</span> —
        ${copy.tagline}
      </p>
      <p class="foot-copy" id="footCopy">${copy.copyright}</p>
      <p class="foot-source" id="footSource"><a href="${copy.sourceUrl}" rel="noopener noreferrer">Source on GitHub</a></p>
    </div>
  </div>
</footer>
`.trim();
}

/** Apply footer copyright / source link from the session payload. */
function applySiteChrome(data = {}) {
  const anon = Boolean(data.anon);
  const el = $("#footCopy");
  if (el) el.textContent = data.copyright || COPY.copyright;
  const src = $("#footSource");
  if (src) {
    const url = anon ? "" : (data.sourceUrl || COPY.sourceUrl || "");
    src.hidden = !url;
    const a = src.querySelector("a");
    if (a && url) a.href = url;
  }
}

async function refreshChrome() {
  try {
    const res = await fetch("/api/public/session", { credentials: "same-origin", cache: "no-store" });
    if (res.ok) applySiteChrome(await res.json());
  } catch { /* offline — defaults from COPY remain */ }
}

/**
 * Inject the shared footer.
 * Replaces #site-footer, or any legacy #waitlist / #siteFoot node.
 */
export function mountSiteChrome() {
  const html = buildSiteChromeHtml();
  const host = $("#site-footer");
  const legacy = $("#waitlist") || $("#siteFoot");

  if (host) {
    host.insertAdjacentHTML("afterend", html);
    host.remove();
  } else if (legacy) {
    legacy.insertAdjacentHTML("beforebegin", html);
    legacy.remove();
  } else if (!$("#siteFoot")) {
    document.body.insertAdjacentHTML("beforeend", html);
  }

  // Drop leftover signup CTAs from older HTML.
  $("#navNotify")?.remove();
  document.querySelectorAll(".nav-cta").forEach((el) => el.remove());

  refreshChrome();
}

/** @deprecated signup removed — kept as no-op for older imports */
export function openNotify() {}
export function closeNotify() {}
export function bindNotify() {}
