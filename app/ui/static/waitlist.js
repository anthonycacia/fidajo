/**
 * Private Waitlist page — loads /api/waitlist (session-auth) and renders both lists.
 */
import { esc } from "/shared/lib.js";

const $ = (sel) => document.querySelector(sel);

function bdsLabel(tried) {
  const bits = [];
  if ((tried || []).includes("off")) bits.push("tried to turn Avoid off");
  if ((tried || []).includes("prefer")) bits.push("tried Prefer");
  return bits.join(" · ");
}

function rowHtml(e) {
  const note = e.note ? esc(e.note) : "<em class=\"fine\">(no note)</em>";
  const sim = e.sim ? ' <span class="waitlist-sim">sim</span>' : "";
  const bds = bdsLabel(e.bds_tried);
  const flag = bds ? `<p class="waitlist-bds">BDS lock: ${esc(bds)}</p>` : "";
  return `<li class="waitlist-row">
    <div class="waitlist-meta">
      <strong>${esc(e.email)}</strong>${sim}
      <span class="fine">${esc(e.at || "—")} · ${esc(e.source || "")}</span>
    </div>
    <p class="waitlist-note">${note}</p>
    ${flag}
  </li>`;
}

function listHtml(list) {
  const empty = !list.entries.length
    ? `<p class="pane-empty">${list.available ? "No signups yet." : "List not mounted on this host."}</p>`
    : `<ol class="waitlist-list">${list.entries.map(rowHtml).join("")}</ol>`;
  const only = (list.bds_only || []).map((row) => {
    const where = row.area ? ` · ${esc(row.area)}` : "";
    return `<li class="waitlist-row">
      <div class="waitlist-meta"><strong>No email</strong>
        <span class="fine">${esc(row.at || "—")}${where} · visitor ${esc(row.visitor || "")}</span>
      </div>
      <p class="waitlist-bds">BDS lock: ${esc(bdsLabel(row.tried))}</p>
    </li>`;
  }).join("");
  const onlyBlock = only
    ? `<h3 class="waitlist-sub">Tried the lock, no message</h3><ol class="waitlist-list">${only}</ol>`
    : "";
  return `<section class="waitlist-card" data-list="${esc(list.id)}">
    <header class="waitlist-card-head">
      <h2>${esc(list.label)}</h2>
      <span class="fine">${list.count} shown</span>
    </header>
    ${empty}
    ${onlyBlock}
  </section>`;
}

async function load() {
  const root = $("#waitlistRoot");
  const sim = $("#showSim")?.checked ? "?sim=1" : "";
  root.innerHTML = `<p class="pane-empty">Loading…</p>`;
  try {
    const res = await fetch(`/api/waitlist${sim}`, { credentials: "same-origin", cache: "no-store" });
    if (res.status === 401) {
      location.href = "/login";
      return;
    }
    if (!res.ok) throw new Error(`${res.status}`);
    const data = await res.json();
    root.innerHTML = (data.lists || []).map(listHtml).join("") || `<p class="pane-empty">No lists.</p>`;
  } catch (err) {
    root.innerHTML = `<p class="pane-empty">Could not load waitlist (${esc(String(err))}).</p>`;
  }
}

$("#refreshBtn")?.addEventListener("click", () => load());
$("#showSim")?.addEventListener("change", () => load());
load();
