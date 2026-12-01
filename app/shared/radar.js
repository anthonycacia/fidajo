/**
 * Radar ("match shape") glyph: one spoke per AXES entry, so every job draws its own
 * polygon. Big and round = strong match everywhere; spiky = strong in some axes only.
 * Callers should pass shapeMeters() so unset Tailor axes are 0 (vertex at center).
 * Returns an SVG string (no DOM access).
 */
import { AXES } from "./score.js";

const f = (n) => n.toFixed(1);

/** Axis positions start at 12 o'clock and go clockwise. */
function point(cx, cy, r, i) {
  const a = -Math.PI / 2 + (i * 2 * Math.PI) / AXES.length;
  return [cx + r * Math.cos(a), cy + r * Math.sin(a), Math.cos(a)];
}

const ring = (cx, cy, r) => AXES.map((_, i) => point(cx, cy, r, i).slice(0, 2).map(f).join(",")).join(" ");

/**
 * Map 0–100 meters to a display radius fraction.
 * Unset/zero stay at center; tiny non-zero values get a soft floor so the polygon
 * keeps visible area instead of collapsing into a hairline spike.
 */
function displayFrac(raw) {
  const t = Math.max(0, Math.min(1, (raw ?? 0) / 100));
  if (t <= 0) return 0;
  // Soft floor (~12%) + slight ease so mid values fill more of the disk.
  return 0.12 + 0.88 * Math.pow(t, 0.85);
}

/**
 * @param {Record<string, number>} meters axis key -> 0-100
 * @param {{tone?: string, big?: boolean}} opts
 */
export function radarSvg(meters, { tone = "mid", big = false } = {}) {
  // Compact glyph for table rows; wider canvas with axis labels for the detail view.
  const [w, h, cx, cy, R] = big ? [240, 200, 120, 102, 62] : [52, 52, 26, 26, 22];

  const fracs = AXES.map((a) => displayFrac(meters[a.key]));
  const at = (i, t) => point(cx, cy, R * t, i);
  const shape = AXES.map((_, i) => at(i, fracs[i]).slice(0, 2).map(f).join(",")).join(" ");

  // Skip dots piled at the center so sparse shapes don't look like a smear of points.
  const dots = AXES.map((_, i) => {
    if (fracs[i] < 0.08) return "";
    const [x, y] = at(i, fracs[i]);
    return `<circle cx="${f(x)}" cy="${f(y)}" r="${big ? 3.2 : 1.8}"/>`;
  }).join("");

  let extra = "";
  if (big) {
    const spokes = AXES.map((_, i) => {
      const [x, y] = at(i, 1);
      return `<line x1="${cx}" y1="${cy}" x2="${f(x)}" y2="${f(y)}"/>`;
    }).join("");
    const labels = AXES.map((a, i) => {
      const [x, y, cos] = point(cx, cy, R + 12, i);
      const anchor = cos > 0.3 ? "start" : cos < -0.3 ? "end" : "middle";
      const dy = i === 0 ? -4 : y > cy + R * 0.6 ? 10 : 3;
      return `<text x="${f(x)}" y="${f(y + dy)}" text-anchor="${anchor}">${a.label} <tspan>${Math.round(meters[a.key] ?? 0)}</tspan></text>`;
    }).join("");
    extra = `<g class="rad-spokes">${spokes}</g><g class="rad-labels">${labels}</g>`;
  }

  // Faint disk under the shape so thin polygons still read as "area" against the grid.
  const under = `<circle class="rad-under" cx="${cx}" cy="${cy}" r="${f(R * 0.22)}"/>`;

  const alt = AXES.map((a) => `${a.label} ${Math.round(meters[a.key] ?? 0)}`).join(", ");
  return `<svg class="radar ${tone}${big ? " big" : ""}" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="Match shape: ${alt}">
    <polygon class="rad-grid" points="${ring(cx, cy, R)}"/><polygon class="rad-grid mid" points="${ring(cx, cy, R * 0.5)}"/>
    ${under}${extra}<polygon class="rad-shape" points="${shape}"/><g class="rad-dots">${dots}</g></svg>`;
}
