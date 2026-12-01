/**
 * Private ad-hoc prepare — POST /api/prepare, then download links + previews.
 * Long-running: local model may take minutes; status text keeps the UI honest.
 */
const $ = (sel) => document.querySelector(sel);

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

function setStatus(msg, kind = "") {
  const el = $("#status");
  el.textContent = msg || "";
  el.className = `prepare-status${kind ? ` ${kind}` : ""}`;
}

function paintResult(data) {
  const results = $("#results");
  results.hidden = false;
  const bits = [
    `${data.title} · ${data.company}`,
    data.fit_score != null ? `AI fit ${data.fit_score}` : null,
    data.secs != null ? `${data.secs}s` : null,
  ].filter(Boolean);
  $("#meta").textContent = bits.join(" — ");
  if (data.fit_rationale) {
    $("#meta").textContent += `\n${data.fit_rationale}`;
    $("#meta").style.whiteSpace = "pre-wrap";
  }

  $("#downloads").innerHTML = (data.files || []).map((n) =>
    `<a class="btn ghost" href="/api/prepare/${encodeURIComponent(data.id)}/file/${encodeURIComponent(n)}">${esc(n)}</a>`
  ).join("");

  $("#docs").innerHTML = (data.docs || []).map((d, i) =>
    `<details class="prepare-doc" ${i === 0 ? "open" : ""}>
      <summary>${esc(d.title)}</summary>
      <pre>${esc(d.text || "")}</pre>
    </details>`
  ).join("");
}

$("#prepareForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const jd = $("#jd").value.trim();
  if (jd.length < 80) {
    setStatus("Paste a fuller job description first.", "err");
    return;
  }
  const btn = $("#runBtn");
  btn.disabled = true;
  setStatus("Preparing… local model is working. This can take a few minutes.");
  $("#results").hidden = true;
  try {
    const res = await fetch("/api/prepare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({
        jd_text: jd,
        title: $("#title").value.trim(),
        company: $("#company").value.trim(),
        location: $("#location").value.trim(),
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Prepare failed (${res.status})`);
    }
    paintResult(data);
    setStatus("Done — preview below, or download the files.", "ok");
  } catch (err) {
    setStatus(err.message || "Prepare failed.", "err");
  } finally {
    btn.disabled = false;
  }
});

$("#clearBtn")?.addEventListener("click", () => {
  $("#prepareForm").reset();
  $("#results").hidden = true;
  setStatus("");
});
