/**
 * Recruiter-email hygiene — paste/.eml in, automatic checks out.
 *
 * Client-side: headers, scam wording, hidden chars, suspicious links, header SPF/DKIM/DMARC.
 * Server-side (domains/IPs only, never the body): MX/SPF/DMARC DNS + optional AbuseIPDB.
 *
 * Aligned with common OWASP phishing / email auth guidance and NIST SP 800-177 style checks
 * (authenticate the channel; treat body content and lookalikes as separate risk).
 */
import { esc } from "./lib.js";

const FREE = new Set(["gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "proton.me", "icloud.com", "aol.com",
  "mail.com", "gmx.com", "yandex.com", "live.com", "msn.com", "me.com"]);

/** Phrases commonly used in recruitment / payment scams (OWASP phishing-adjacent). */
const SCAM = [
  /wire\s+transfer/i, /processing\s+fee/i, /application\s+fee/i, /training\s+fee/i,
  /google\s+chat/i, /whatsapp\s+only/i, /signal\s+only/i, /telegram\s+(?:only|chat)/i,
  /crypto(?:currency)?\s+payment/i, /western\s+union/i, /moneygram/i, /gift\s*card/i,
  /hire\s+immediately/i, /no\s+interview\s+required/i, /work\s+from\s+home\s+kit/i,
  /send\s+(?:your\s+)?(?:ssn|social\s+security|bank\s+details|routing\s+number)/i,
  /urgent(?:ly)?\s+(?:needed|required|respond|reply)/i, /act\s+now\s+or\s+lose/i,
  /click\s+(?:the\s+)?(?:link|here)\s+(?:immediately|now)/i,
  /verify\s+(?:your\s+)?(?:account|identity|ssn|banking)/i,
  /you\s+have\s+been\s+selected/i, /congratulations.{0,40}(?:hired|selected|offer)/i,
  /remote\s+check\s+(?:deposit|cashing)/i, /overpayment/i, /refund\s+the\s+difference/i,
];

const SHORTENER = /(?:bit\.ly|t\.co|tinyurl\.com|goo\.gl|ow\.ly|is\.gd|buff\.ly|cutt\.ly|rebrand\.ly|rb\.gy)\b/i;
const IP_URL = /https?:\/\/(?:\d{1,3}\.){3}\d{1,3}(?:[:/]|\b)/i;
const IPV4 = /\b(?:(?:25[0-5]|2[0-4]\d|[01]?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d?\d)\b/g;
/** Prefer MTA bracket forms — loose colon scans also match Date times like 02:11:26. */
const RECVD_V6 = /\[(?:IPv6:)?([0-9a-f:]+)\]/gi;
const RECVD_V4 = /\[((?:(?:25[0-5]|2[0-4]\d|[01]?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d?\d))\]/g;
const URL_RE = /\bhttps?:\/\/[^\s<>"')\]]+/gi;
const EMAIL_RE = /[\w.+-]+@([\w.-]+\.[a-z]{2,})/gi;

/** Zero-width / bidi / soft-hyphen tricks used to hide payloads (NIST/OWASP-adjacent). */
const HIDDEN_CHARS = /[\u200B-\u200F\u202A-\u202E\u2060-\u2064\u2066-\u2069\uFEFF\u00AD]/g;

/**
 * Well-known RFC822 field names — used to unglue pastes like `From:MIME-Version:…`.
 * Longer names first; `(?<![A-Za-z0-9-])` so "To" does not split inside "Reply-To".
 */
const HDR_TOKEN = "(?<![A-Za-z0-9-])(?:Content-Transfer-Encoding|Content-Disposition|Authentication-Results|"
  + "Content-Type|Content-ID|MIME-Version|Return-Path|Reply-To|Message-ID|Received-SPF|"
  + "DKIM-Signature|Subject|Sender|Received|From|Date|Bcc|Cc|To|X-[\\w-]+):";

/** Some clients paste headers as one line; split before the next field name. */
function unglueHeaders(text) {
  return String(text || "").replace(/[^\r\n]+/g, (line) => {
    const hits = line.match(new RegExp(HDR_TOKEN, "gi")) || [];
    if (hits.length < 2) return line;
    return line
      .replace(new RegExp(`(?<=\\S)(?=${HDR_TOKEN})`, "gi"), "\n")
      .replace(new RegExp(`\\s+(?=${HDR_TOKEN})`, "gi"), "\n");
  });
}

const hdr = (text, name) => {
  const slice = unglueHeaders(String(text || "").slice(0, 12000));
  // One field only — stop at next known header (space-separated or glued) or newline.
  const re = new RegExp(
    `^${name}:\\s*([^\\r\\n]*?)(?=\\s*${HDR_TOKEN}|\\r?\\n|$)`,
    "im",
  );
  const m = slice.match(re);
  if (m) return m[1].replace(/\r?\n[ \t]+/g, " ").trim().replace(/\s+/g, " ");
  // Folded RFC 5322 headers (normal path).
  const folded = new RegExp(`^${name}:\\s*([^\\r\\n]*(?:\\r?\\n[ \\t]+[^\\r\\n]*)*)`, "im");
  const m2 = slice.match(folded);
  return m2 ? m2[1].replace(/\r?\n[ \t]+/g, " ").trim().replace(/\s+/g, " ") : "";
};

const addrDomain = (from) => {
  const m = (from || "").match(/[\w.+-]+@([\w.-]+\.[a-z]{2,})/i);
  return m ? m[1].toLowerCase() : "";
};

const compact = (s) => String(s || "").toLowerCase().replace(/[^a-z0-9]/g, "");

/** Levenshtein distance — short strings only (company labels / domain labels). */
function editDistance(a, b) {
  if (a === b) return 0;
  if (!a.length) return b.length;
  if (!b.length) return a.length;
  const row = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 0; i < a.length; i++) {
    let prev = i; let cur = i + 1;
    for (let j = 0; j < b.length; j++) {
      const next = a[i] === b[j] ? prev : Math.min(prev, cur, row[j + 1]) + 1;
      prev = row[j + 1];
      row[j + 1] = next;
      cur = next;
    }
  }
  return row[b.length];
}

/**
 * Flag lookalike domains: off-by-one / transposition vs company name or known employer domains.
 * Exact matches are not squats; free-mail is handled separately.
 * Without a company / known baseline, returns noBaseline — caller should not treat that as a pass.
 */
export function domainSquat(company, domain, knownDomains = []) {
  if (!domain || FREE.has(domain)) return { suspect: false, noBaseline: true };
  const label = compact(domain.split(".")[0]);
  const companyTok = compact(company);
  const knownLabels = knownDomains.map((d) => compact(String(d).split(".")[0])).filter((x) => x.length >= 3);
  const targets = [...new Set([companyTok, ...knownLabels].filter((t) => t && t.length >= 4))];
  if (!label || label.length < 3 || !targets.length) return { suspect: false, noBaseline: true };

  for (const target of targets) {
    // Substring containment only when lengths are close — otherwise "soft" hides "software".
    const lenRatio = Math.min(label.length, target.length) / Math.max(label.length, target.length);
    if (label === target) return { suspect: false, match: target, noBaseline: false };
    if (lenRatio >= 0.85 && (target.includes(label) || label.includes(target))) {
      return { suspect: false, match: target, noBaseline: false };
    }
    const dist = editDistance(label, target);
    const threshold = target.length >= 8 ? 2 : 1;
    if (dist > 0 && dist <= threshold) {
      return {
        suspect: true, distance: dist, expected: target, found: label, noBaseline: false,
        note: `possible domain squat: “${label}” is ${dist} letter${dist === 1 ? "" : "s"} from “${target}”`,
      };
    }
    const strip = (s) => s.replace(/[aeiou]/g, "");
    const a = strip(label); const b = strip(target);
    if (a.length >= 4 && b.length >= 4 && a !== b && editDistance(a, b) <= 1) {
      return {
        suspect: true, distance: editDistance(label, target), expected: target, found: label, noBaseline: false,
        note: `possible domain squat: “${label}” closely mimics “${target}”`,
      };
    }
  }
  return { suspect: false, noBaseline: false };
}

/** Compare company name tokens to the mail domain's registrable label. */
function companyAlign(company, domain) {
  if (!company || !domain) return { ok: null, note: "no company/domain to compare" };
  if (FREE.has(domain)) return { ok: false, note: "free-mail domain is not a company domain" };
  const label = compact(domain.split(".")[0]);
  const token = compact(company);
  if (token.length < 4 || label.length < 3) return { ok: null, note: "name too short to compare" };
  if (token.includes(label) || label.includes(token.slice(0, Math.min(8, token.length)))) {
    return { ok: true, note: "company name aligns with mail domain" };
  }
  return { ok: false, note: "company name vs mail domain mismatch" };
}

/** Display-name in From: often "Nexamp Recruiting <person@gmail.com>". */
function fromDisplayName(from) {
  const m = String(from || "").match(/^"?([^"<]+)"?\s*</);
  return m ? m[1].trim() : "";
}

/** Guess an employer label from From display / Subject when the user did not type one. */
export function inferCompany(text) {
  const raw = String(text || "").slice(0, 12000);
  const from = hdr(raw, "From") || "";
  const display = fromDisplayName(from)
    .replace(/\b(recruiting|recruiter|talent|hr|hiring|careers|team|inc\.?|llc|corp\.?)\b/gi, " ")
    .replace(/\s+/g, " ").trim();
  if (display.length >= 3 && display.length <= 60 && !/@/.test(display)) return display;
  const subject = hdr(raw, "Subject");
  const m = subject.match(/\bat\s+([A-Z][\w&.-]{2,}(?:\s+[A-Z][\w&.-]{2,}){0,3})\b/);
  return m ? m[1].trim() : "";
}

/**
 * Read DKIM/SPF/DMARC verdicts stamped in pasted headers.
 *
 * A paste cannot prove which MTA created Authentication-Results. Positive results
 * therefore remain reported/unverified and must not increase trust. Explicit
 * failures are still useful conservative warnings.
 */
function headerAuthFlags(raw) {
  const ar = hdr(raw, "Authentication-Results");
  const receivedSpf = hdr(raw, "Received-SPF");
  const flags = [];
  if (!ar) {
    if (/^DKIM-Signature:/im.test(raw.slice(0, 12000))) flags.push("DKIM-Signature present (no Authentication-Results)");
    const receivedStatus = (receivedSpf.match(/^\s*(pass|fail|softfail|neutral|none|temperror|permerror)\b/i) || [])[1];
    if (receivedStatus) {
      const status = receivedStatus.toLowerCase();
      flags.push(status === "pass"
        ? "SPF reported pass (unverified Received-SPF header)"
        : `SPF ${status} (header)`);
    }
    return flags;
  }
  for (const method of ["dkim", "spf", "dmarc"]) {
    const match = ar.match(new RegExp(`\\b${method}\\s*=\\s*([a-z0-9_-]+)`, "i"));
    if (!match) continue;
    const status = match[1].toLowerCase();
    const label = method.toUpperCase();
    flags.push(status === "pass"
      ? `${label} reported pass (unverified header)`
      : `${label} ${status} (header)`);
  }
  return flags;
}

function scanHiddenChars(raw) {
  const hits = raw.match(HIDDEN_CHARS) || [];
  if (!hits.length) return { count: 0, flags: [] };
  const kinds = new Set();
  for (const ch of hits) {
    const c = ch.codePointAt(0);
    if (c >= 0x202A && c <= 0x202E) kinds.add("bidi override");
    else if (c === 0xFEFF || c === 0x00AD) kinds.add("BOM/soft-hyphen");
    else kinds.add("zero-width");
  }
  return {
    count: hits.length,
    flags: [`hidden/invisible characters (${hits.length}: ${[...kinds].join(", ")})`],
  };
}

function extractUrls(raw) {
  return [...new Set((raw.match(URL_RE) || []).map((u) => u.replace(/[)\].,;:]+$/, "")).slice(0, 40))];
}

function isPrivateOrLocalV6(ip) {
  const s = ip.toLowerCase();
  if (s === "::1" || s === "::") return true;
  // fe80::/10 link-local, fc00::/7 ULA, ::ffff:x.x.x.x mapped (IPv4 handled separately)
  if (s.startsWith("fe8") || s.startsWith("fe9") || s.startsWith("fea") || s.startsWith("feb")) return true;
  if (s.startsWith("fc") || s.startsWith("fd")) return true;
  if (s.startsWith("::ffff:")) return true;
  return false;
}

/** True for a real IPv6 literal — rejects clock times (02:11:26) and truncated hextet runs. */
function isPlausibleIpv6(ip) {
  const s = String(ip || "").toLowerCase();
  if (!s.includes(":") || /[^0-9a-f:]/.test(s)) return false;
  if (/^\d{1,2}:\d{2}(:\d{2})?$/.test(s)) return false; // Date header HH:MM[:SS]
  // Lone leading ":" is only valid as part of "::" compression.
  if (s.startsWith(":") && !s.startsWith("::")) return false;
  if (s.endsWith(":") && !s.endsWith("::")) return false;
  if ((s.match(/::/g) || []).length > 1) return false;
  if (s.includes("::")) {
    const [left, right] = s.split("::");
    const L = left ? left.split(":").filter(Boolean) : [];
    const R = right ? right.split(":").filter(Boolean) : [];
    if (L.length + R.length > 7) return false;
    return [...L, ...R].every((h) => /^[0-9a-f]{1,4}$/.test(h));
  }
  const parts = s.split(":");
  return parts.length === 8 && parts.every((h) => /^[0-9a-f]{1,4}$/.test(h));
}

function extractIps(raw) {
  const out = [];
  const seen = new Set();
  const pushV4 = (ip) => {
    if (seen.has(ip)) return;
    if (ip.startsWith("10.") || ip.startsWith("127.") || ip.startsWith("192.168.") || ip.startsWith("169.254.")) return;
    const second = Number(ip.split(".")[1]);
    if (ip.startsWith("172.") && second >= 16 && second <= 31) return;
    seen.add(ip);
    out.push(ip);
  };
  const pushV6 = (ip) => {
    const v = String(ip || "").toLowerCase();
    if (seen.has(v) || !isPlausibleIpv6(v) || isPrivateOrLocalV6(v)) return;
    seen.add(v);
    out.push(v);
  };

  // Received / literal hosts first (authoritative in .eml pastes).
  for (const m of raw.matchAll(RECVD_V4)) pushV4(m[1]);
  for (const m of raw.matchAll(RECVD_V6)) pushV6(m[1]);
  for (const m of raw.matchAll(IPV4)) {
    pushV4(m[0]);
    if (out.length >= 8) return out;
  }
  // Bare IPv6 only when compressed (::) — avoids Date-time false positives.
  for (const m of raw.matchAll(/\b[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}\b/gi)) {
    if (!m[0].includes("::") && m[0].split(":").length !== 8) continue;
    pushV6(m[0]);
    if (out.length >= 8) break;
  }
  return out;
}

function extractDomains(raw, senderDomain) {
  const out = [];
  const seen = new Set();
  const add = (d) => {
    const dom = String(d || "").toLowerCase().replace(/^www\./, "");
    if (!dom || seen.has(dom) || FREE.has(dom)) return;
    if (!/^[a-z0-9.-]+\.[a-z]{2,}$/.test(dom)) return;
    seen.add(dom);
    out.push(dom);
  };
  add(senderDomain);
  add(addrDomain(hdr(raw, "Reply-To")));
  for (const m of raw.matchAll(EMAIL_RE)) add(m[1]);
  for (const u of extractUrls(raw)) {
    try { add(new URL(u).hostname); } catch { /* ignore */ }
  }
  return out.slice(0, 6);
}

function scanLinks(raw, senderDomain) {
  const flags = [];
  const urls = extractUrls(raw);
  let shortener = 0;
  let ipUrl = 0;
  let oddTld = 0;
  for (const u of urls) {
    if (SHORTENER.test(u)) shortener += 1;
    if (IP_URL.test(u)) ipUrl += 1;
    try {
      const host = new URL(u).hostname.toLowerCase();
      if (/\.(xyz|top|click|icu|buzz|gq|tk|ml|cf|work)$/i.test(host)) oddTld += 1;
      if (/@/.test(u.replace(/^https?:\/\//, ""))) flags.push("URL embeds credentials or userinfo (@)");
    } catch { /* ignore */ }
  }
  if (shortener) flags.push(`URL shortener link(s) (${shortener})`);
  if (ipUrl) flags.push(`link uses raw IP address (${ipUrl})`);
  if (oddTld) flags.push(`unusual link TLD (${oddTld})`);
  if (urls.length >= 12) flags.push(`high link density (${urls.length})`);
  if (senderDomain && urls.length) {
    const foreign = urls.filter((u) => {
      try {
        const h = new URL(u).hostname.toLowerCase().replace(/^www\./, "");
        return h && h !== senderDomain && !h.endsWith(`.${senderDomain}`) && !FREE.has(h);
      } catch { return false; }
    }).length;
    if (foreign >= 3 && !FREE.has(senderDomain)) flags.push(`many links off sender domain (${foreign})`);
  }
  return { flags, urls: urls.slice(0, 12), count: urls.length };
}

/** Detect MIME attachments — PDF alone is caution; active content is high risk. */
function scanAttachments(raw) {
  const text = String(raw || "");
  const names = [];
  const seen = new Set();
  const add = (n) => {
    const encoded = String(n || "").trim().replace(/^["']|["']$/g, "");
    let name = encoded;
    try {
      name = decodeURIComponent(encoded);
    } catch {
      // Keep malformed input scanable (including a dangerous extension) instead of aborting analysis.
    }
    name = name.replace(/[\u0000-\u001f\u007f]/g, "").trim();
    if (!name || name.length > 180 || seen.has(name.toLowerCase())) return;
    seen.add(name.toLowerCase());
    names.push(name);
  };
  for (const m of text.matchAll(/filename\*\s*=\s*(?:UTF-8''|utf-8'')([^;\s\r\n]+)/gi)) add(m[1]);
  for (const m of text.matchAll(/filename\s*=\s*"([^"]+)"/gi)) add(m[1]);
  for (const m of text.matchAll(/filename\s*=\s*([^;\s\r\n]+)/gi)) add(m[1]);
  const disposition = /Content-Disposition:\s*attachment/i.test(text);
  if (disposition && !names.length) names.push("(unnamed attachment)");
  const riskyRe = /\.(?:exe|scr|js|vbs|bat|cmd|ps1|iso|img|html?|htm|docm|xlsm|jar)$/i;
  const pdfRe = /\.pdf$/i;
  const risky = names.filter((n) => riskyRe.test(n));
  const pdfs = names.filter((n) => pdfRe.test(n));
  const flags = [];
  if (risky.length) flags.push(`high-risk attachment(s): ${risky.slice(0, 3).join(", ")}`);
  else if (pdfs.length) flags.push(`PDF attachment(s): ${pdfs.slice(0, 3).join(", ")}`);
  else if (names.length) flags.push(`attachment(s) present: ${names.slice(0, 3).join(", ")}`);
  return { names: names.slice(0, 8), risky, pdfs, flags, hasAttach: names.length > 0 };
}

/** Split paste into header block + body (works for headers-only, body-only, or full .eml). */
function splitParts(raw) {
  const text = String(raw || "");
  const m = text.match(/\r?\n\r?\n/);
  if (!m) {
    // No blank line: treat as headers if it looks like RFC822, else body-only.
    const looksHeader = /^(From|To|Subject|Received|Authentication-Results|DKIM-Signature|Return-Path|MIME-Version):/im.test(text.slice(0, 2000));
    return looksHeader
      ? { headers: text, body: "", kind: "headers" }
      : { headers: "", body: text, kind: "body" };
  }
  const idx = m.index;
  const headers = text.slice(0, idx);
  const body = text.slice(idx + m[0].length);
  if (!headers.trim()) return { headers: "", body: text, kind: "body" };
  if (!body.trim()) return { headers, body: "", kind: "headers" };
  return { headers, body, kind: "full" };
}

/** Find a short evidence snippet around the first regex/string match. */
function findQuote(hay, needle, radius = 70) {
  if (!hay || !needle) return null;
  let idx = -1;
  let matched = "";
  if (needle instanceof RegExp) {
    const m = hay.match(needle);
    if (!m) return null;
    idx = m.index;
    matched = m[0];
  } else {
    idx = hay.toLowerCase().indexOf(String(needle).toLowerCase());
    if (idx < 0) return null;
    matched = hay.slice(idx, idx + String(needle).length);
  }
  // Prefer the single line that contains the match (avoids glued multi-header blurbs).
  const lineStart = hay.lastIndexOf("\n", idx) + 1;
  const lineEnd = (() => { const n = hay.indexOf("\n", idx); return n < 0 ? hay.length : n; })();
  const line = hay.slice(lineStart, lineEnd).trim();
  if (line && line.length <= 220) {
    return { quote: line, match: matched.slice(0, 80) };
  }
  const start = Math.max(0, idx - radius);
  const end = Math.min(hay.length, idx + matched.length + radius);
  let snippet = hay.slice(start, end).replace(/\s+/g, " ").trim();
  if (start > 0) snippet = "…" + snippet;
  if (end < hay.length) snippet += "…";
  return { quote: snippet.slice(0, 220), match: matched.slice(0, 80) };
}

/**
 * Parse headers-only, body-only, or full message. Company optional.
 */
export function parseMail(text, company, knownDomains = [], jobTitle = "") {
  // Normalize glued header pastes so From:/MIME-Version: etc. stay on separate lines.
  const raw = unglueHeaders(String(text || "").slice(0, 100_000));
  const parts = splitParts(raw);
  const headerBlock = parts.headers || (parts.kind === "body" ? "" : raw.slice(0, 12000));
  const bodyBlock = parts.body || (parts.kind === "body" ? raw : "");
  const scan = `${headerBlock}\n${bodyBlock}`;

  const inferred = company || inferCompany(headerBlock || raw);
  const fromHdr = hdr(headerBlock, "From");
  // Only scavenge a bare address from the paste when there is no From: header at all.
  // If From exists but lacks @domain, do not steal Reply-To / body addresses into pathDomains.from.
  const fromLoose = !fromHdr
    ? ((raw.match(/[\w.+-]+@[\w.-]+\.[a-z]{2,}/i) || [""])[0])
    : "";
  const from = fromHdr || fromLoose;
  const replyTo = hdr(headerBlock, "Reply-To");
  const subject = hdr(headerBlock, "Subject");
  const messageId = hdr(headerBlock, "Message-ID");
  const sentAt = hdr(headerBlock, "Date");
  const returnPath = hdr(headerBlock, "Return-Path");
  // Keep From vs Reply-To distinct — never collapse pathDomains.from onto a Reply-To fallback.
  const fromDomain = addrDomain(fromHdr) || (!fromHdr ? addrDomain(fromLoose) : "");
  const replyDomain = addrDomain(replyTo);
  const returnDomain = addrDomain(returnPath);
  const domain = fromDomain || replyDomain; // primary domain for intel / age
  const display = fromDisplayName(from);
  const flags = [];
  const quotes = {}; // checkId -> {quote, match, where}

  const mark = (id, where, needle) => {
    const src = where === "body" ? bodyBlock : where === "headers" ? headerBlock : scan;
    const q = findQuote(src, needle);
    if (q) quotes[id] = { ...q, where: where || parts.kind };
  };

  if (!domain) flags.push("no sender domain found");
  else if (!fromDomain && replyDomain) {
    flags.push("From domain missing — using Reply-To for domain checks");
  }
  if (domain && FREE.has(domain)) {
    flags.push(`free-mail contact (${domain})`);
    mark("freemail", "headers", domain);
  }
  if (replyDomain && fromDomain && replyDomain !== fromDomain) {
    flags.push(`Reply-To domain differs (${replyDomain})`);
    mark("replyto", "headers", replyTo.slice(0, 120));
  }
  if (returnDomain && fromDomain && returnDomain !== fromDomain) {
    flags.push(`Return-Path domain differs (${returnDomain})`);
    mark("returnpath", "headers", returnPath.slice(0, 120));
  }
  // Pin the address only (not a greedy From:.* span across glued headers).
  if (from) {
    const pin = (from.match(/[\w.+-]+@[\w.-]+\.[a-z]{2,}/i) || [from.slice(0, 80)])[0];
    mark("from", "headers", pin.slice(0, 120));
  }

  const hidden = scanHiddenChars(scan);
  flags.push(...hidden.flags);
  if (hidden.count) mark("hidden", parts.kind === "headers" ? "headers" : "body", HIDDEN_CHARS);

  const scamHits = [];
  const scamPhrases = [];
  for (const re of SCAM) {
    // Reset lastIndex for global-safe reuse; patterns are non-global but keep this defensive.
    re.lastIndex = 0;
    const m = (bodyBlock || scan).match(re) || scan.match(re);
    if (m) {
      const phrase = m[0].replace(/\s+/g, " ").trim();
      scamPhrases.push(phrase);
      flags.push(`scam-like phrasing: ${phrase}`);
      scamHits.push(re);
    }
  }
  if (scamHits[0]) {
    mark("scam", bodyBlock ? "body" : "headers", scamHits[0]);
    // Keep every triggered phrase so the UI can highlight them all.
    if (quotes.scam) quotes.scam.phrases = scamPhrases.slice(0, 8);
  }

  flags.push(...headerAuthFlags(headerBlock || raw));
  const ar = hdr(headerBlock, "Authentication-Results");
  if (ar) mark("auth-header", "headers", /Authentication-Results:.*/i);
  else if (/^DKIM-Signature:/im.test(headerBlock)) mark("auth-header", "headers", /DKIM-Signature:.*/i);

  const links = scanLinks(scan, domain);
  flags.push(...links.flags);
  if (links.urls[0]) mark("links", bodyBlock ? "body" : "headers", links.urls[0]);

  const ips = extractIps(scan);
  if (ips.length) {
    flags.push(`embedded IP address(es): ${ips.slice(0, 3).join(", ")}`);
    mark("ips", parts.kind === "body" ? "body" : "headers", ips[0]);
  }

  const attachments = scanAttachments(scan);
  flags.push(...attachments.flags);
  if (attachments.names[0]) {
    mark("attach", parts.kind === "body" ? "body" : "headers", attachments.names[0]);
  }

  const known = (knownDomains || []).map((d) => String(d).toLowerCase()).filter(Boolean);
  // Only the user-typed company (not inferred display name) is a safe squat / align baseline —
  // scammers set display names that match their own squat domain, which would fake a "match".
  const userCompany = String(company || "").trim();
  const squat = domainSquat(userCompany, domain, known);
  if (squat.suspect) {
    flags.push(squat.note);
    mark("squat", "headers", domain);
  }

  // "Matches expected employer" must not fire from guessed names — only the optional field.
  const align = userCompany
    ? companyAlign(userCompany, domain)
    : { ok: null, note: "no expected company typed" };
  if (align.ok === false) flags.push(align.note);
  else if (align.ok === true) flags.push(align.note);

  // From / Reply-To / Return-Path domain agreement (common redirect/mule pattern).
  const pathDomains = {
    from: fromDomain || "",
    replyTo: replyDomain || "",
    returnPath: returnDomain || "",
  };
  const pathSet = [...new Set(Object.values(pathDomains).filter(Boolean))];
  if (pathSet.length > 1) {
    flags.push(`header path domains differ (${pathSet.join(" vs ")})`);
    mark("path", "headers", fromDomain || pathSet[0]);
  }

  let postingDomainMatch = null;
  if (domain && known.length) {
    postingDomainMatch = known.some((d) => d === domain || domain.endsWith(`.${d}`) || d.endsWith(`.${domain}`));
    if (postingDomainMatch) flags.push("sender domain matches expected contacts");
    else flags.push("sender domain not among expected contacts");
  }

  const subjectNorm = subject.toLowerCase();
  const companyNorm = (inferred || "").toLowerCase();
  const subjectTokens = `${inferred} ${jobTitle}`.toLowerCase().match(/[a-z0-9]{4,}/g) || [];
  const subjectMatch = subjectTokens.some((t) => subjectNorm.includes(t));
  const displayClaimsCompany = Boolean(companyNorm) && display.toLowerCase().includes(companyNorm.split(/\s+/)[0] || "___");
  const freeMailPivot = Boolean(domain && FREE.has(domain) && inferred
    && (displayClaimsCompany || subjectMatch || /recruit|hiring|hr|talent|internship/i.test(display + " " + subject)));

  if (freeMailPivot) {
    flags.push("free-mail pivot: personal inbox claiming company / recruiting context");
    mark("pivot", "headers", from || domain);
  }

  return {
    from: from.slice(0, 200), replyTo: replyTo.slice(0, 200), subject: subject.slice(0, 200),
    display: display.slice(0, 120), company: inferred, userCompany,
    messageId: messageId.slice(0, 240), sentAt: sentAt.slice(0, 120),
    domain, flags: [...new Set(flags)].slice(0, 24), align, squat, freeMail: FREE.has(domain), freeMailPivot,
    postingDomainMatch, subjectMatch, displayClaimsCompany,
    hiddenCount: hidden.count,
    urls: links.urls,
    ips,
    attachments,
    pathDomains,
    domainsForIntel: extractDomains(scan, domain),
    inputKind: parts.kind,
    quotes,
    preview: scan.slice(0, 4000),
  };
}

/** Stable, privacy-safe duplicate key. The raw Message-ID and body are never persisted or uploaded. */
export async function mailFingerprint(text) {
  const raw = String(text || "").slice(0, 100_000);
  const basis = hdr(raw, "Message-ID") || [
    hdr(raw, "From"), hdr(raw, "Date"), hdr(raw, "Subject"), raw.length,
  ].join("|");
  if (globalThis.crypto?.subtle) {
    const bytes = new TextEncoder().encode(basis);
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 24);
  }
  return [0x811c9dc5, 0x9e3779b9, 0x85ebca6b].map((seed) => {
    let h = seed >>> 0;
    for (const ch of basis) h = Math.imul(h ^ ch.charCodeAt(0), 0x01000193) >>> 0;
    return h.toString(16).padStart(8, "0");
  }).join("");
}

/** Ask the server for MX/SPF/DMARC on one domain (no email body leaves the browser). */
export async function fetchMailAuth(domain, checkUrl = "/api/public/mail-check") {
  if (!domain || FREE.has(domain)) return { signals: [], score: 0 };
  const res = await fetch(checkUrl, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ domain }),
  });
  if (!res.ok) throw new Error("DNS check failed");
  return res.json();
}

/** Domains + IPs only — never the message body. */
export async function fetchMailIntel(domains = [], ips = [], intelUrl = "/api/public/mail-intel") {
  const res = await fetch(intelUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ domains: domains.slice(0, 6), ips: ips.slice(0, 8) }),
  });
  if (!res.ok) throw new Error("Intel check failed");
  return res.json();
}

const has = (items, pattern) => items.some((x) => pattern.test(x));
const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));

/** Merge intel API results into flag/signal lists for scoring. */
function flattenIntel(intel, { senderDomain = "" } = {}) {
  const signals = [];
  const sender = String(senderDomain || "").toLowerCase();
  for (const d of intel?.domains || []) {
    const isSender = sender && d.domain === sender;
    for (const s of d.signals || []) {
      const text = s.text || String(s);
      // Typosquat neighbor hits only count against the sender domain — not random URL hosts.
      if (/possible typosquat/i.test(text) && !isSender) continue;
      signals.push(text);
    }
    // Prefer server-provided age signals; only synthesize when missing.
    const hasAgeSignal = (d.signals || []).some((s) => /domain \(.*\d+d/i.test(s.text || String(s)));
    if (!hasAgeSignal && d.ageDays != null && d.ageDays < 180) {
      signals.push(`young domain age ${d.domain} (${d.ageDays}d)`);
    }
  }
  for (const ip of intel?.ips || []) {
    const score = ip.abuseConfidenceScore;
    const hits = ip.dnsblHits || [];
    if (hits.length) signals.push(`DNSBL hit ${ip.ip}: ${hits.join(", ")}`);
    if (ip.isTor) signals.push(`Tor exit / relay IP (${ip.ip})`);
    if (score == null) {
      if (ip.note) signals.push(`IP ${ip.ip}: ${ip.note}`);
      continue;
    }
    if (score >= 50) signals.push(`IP high risk ${ip.ip} (score ${score})`);
    else if (score >= 25) signals.push(`IP elevated risk ${ip.ip} (score ${score})`);
    else if (hits.length === 0) signals.push(`IP clean on DNSBLs ${ip.ip}`);
  }
  return signals;
}

/** Explainable relationship/security model. Squats and free-mail pivots dominate over raw SPF/DKIM. */
function assess(parsed, auth, intel) {
  const intelFlags = flattenIntel(intel, { senderDomain: parsed.domain });
  const all = [...parsed.flags, ...(auth?.signals || []).map((s) => s.text || String(s)), ...intelFlags];
  let relation = 20;
  if (parsed.postingDomainMatch === true) relation += 45;
  else if (parsed.postingDomainMatch === false) relation -= 25;
  if (parsed.align?.ok === true) relation += 30;
  else if (parsed.align?.ok === false) relation -= 35;
  if (parsed.subjectMatch) relation += 15;
  if (parsed.squat?.suspect) relation -= 40;
  if (parsed.freeMailPivot) relation -= 30;
  if (!parsed.company) relation -= 10;
  relation = clamp(relation, 0, 100);

  let security = 0;
  // Only a future trusted-authserv policy may award positive header-auth points.
  if (has(all, /DKIM verified pass/i)) security += 20;
  if (has(all, /DKIM fail/i)) security -= 35;
  if (has(all, /SPF verified pass/i)) security += 12;
  if (has(all, /SPF fail/i)) security -= 20;
  if (has(all, /DMARC verified pass/i)) security += 20;
  if (has(all, /DMARC fail/i)) security -= 35;
  if (has(all, /MX present/i)) security += 8;
  if (has(all, /no MX/i)) security -= 15;
  if (has(all, /SPF published/i)) security += 5;
  if (has(all, /DMARC published/i)) security += 8;
  if (has(all, /very new domain/i)) security -= 30;
  if (has(all, /young domain/i)) security -= 12;
  if (has(all, /established domain/i)) security += 4;
  if (parsed.freeMail) security -= 15;
  // Penalize only when From and Reply-To both resolve and disagree.
  const assessFrom = parsed.pathDomains?.from || "";
  const assessReply = parsed.pathDomains?.replyTo || addrDomain(parsed.replyTo) || "";
  if (assessFrom && assessReply && assessReply !== assessFrom) security -= 20;
  else if (!assessFrom && assessReply) security -= 8; // incomplete From weakens identity
  if (has(all, /scam-like/i)) security -= 45;
  if (parsed.hiddenCount) security -= Math.min(25, 8 + parsed.hiddenCount);
  if (has(all, /URL shortener/i)) security -= 20;
  // Public IPs in Received headers are normal; penalize only a clickable raw-IP URL.
  if (has(all, /link uses raw IP address/i)) security -= 25;
  if (has(all, /DNSBL hit|IP high risk/i)) security -= 40;
  if (has(all, /IP elevated risk/i)) security -= 20;
  if (has(all, /Tor exit/i)) security -= 25;
  if (parsed.squat?.suspect) security -= 55;
  if (has(all, /possible typosquat/i)) security -= 45;
  if (parsed.freeMailPivot) security -= 40;
  if (has(all, /high-risk attachment/i)) security -= 35;
  else if (has(all, /PDF attachment/i) && has(all, /scam-like/i)) security -= 20;
  else if (has(all, /PDF attachment/i)) security -= 6;
  else if (has(all, /attachment\(s\) present/i)) security -= 4;
  if (has(all, /header path domains differ/i)) security -= 12;
  security = clamp(security, -100, 100);

  let recommendation = "review";
  if (parsed.squat?.suspect || parsed.freeMailPivot || has(all, /scam-like/i)
    || has(all, /DNSBL hit|IP high risk/i) || has(all, /possible typosquat/i)
    || has(all, /high-risk attachment/i)) {
    recommendation = "scam";
  } else if (relation < 45 && parsed.company) recommendation = "discard";
  else if (relation >= 65 && security <= -25) recommendation = "scam";
  else if (relation >= 65 && security >= 0 && !parsed.freeMail) recommendation = "attach";

  const communityWeight = relation >= 65 && ["attach", "scam"].includes(recommendation) && !parsed.freeMailPivot
    ? clamp(Math.round(security / 12), -4, 5) : 0;
  const tone = recommendation === "scam" ? "lo" : recommendation === "attach" ? "hi" : "mid";
  return { relation, security, recommendation, communityWeight, tone, all };
}

function mkCheck(id, label, state, detail, quote) {
  return {
    id, label, state, detail,
    quote: quote?.quote || null,
    match: quote?.match || null,
    where: quote?.where || null,
    phrases: quote?.phrases || null,
  };
}

/**
 * Analysis evidence used in memory while the current message is open.
 * Check states: pass | fail | warn | na (na = not enough input to run this check).
 */
export function mailEvidence(parsed, auth, dnsError = null, fingerprint = "", intel = null) {
  const a = assess(parsed, auth, intel);
  const q = parsed.quotes || {};
  // Only attribute RDAP age to the actual sender domain — never a random URL host.
  const domainIntel = parsed.domain
    ? (intel?.domains || []).find((d) => d.domain === parsed.domain)
    : null;
  const ageDays = domainIntel?.ageDays;
  const ipNotes = (intel?.ips || []).map((ip) => ip.note || `${ip.ip}: score ${ip.abuseConfidenceScore}`).slice(0, 3);
  const hasSender = Boolean(parsed.domain);
  const bodyOnly = parsed.inputKind === "body";
  const headerAuthFail = has(a.all, /(?:DKIM|SPF|DMARC) fail \(header\)/i);
  const headerAuthReported = has(
    a.all,
    /reported pass \(unverified (?:header|Received-SPF header)\)|(?:DKIM|SPF|DMARC) (?:softfail|neutral|none|temperror|permerror|policy) \(header\)/i,
  );
  const headerAuthKnown = headerAuthFail || headerAuthReported;
  const dnsMx = has(a.all, /MX present/i);
  const dnsNoMx = has(a.all, /no MX/i);
  const dnsSpf = has(a.all, /SPF published/i);
  const dnsNoSpf = has(a.all, /no SPF/i);
  const dnsDmarc = has(a.all, /DMARC published/i);
  const dnsNoDmarc = has(a.all, /no DMARC/i);
  const dnsComplete = dnsMx && dnsSpf && dnsDmarc;
  const dnsMissing = [
    dnsNoMx ? "MX" : "",
    dnsNoSpf ? "SPF" : "",
    dnsNoDmarc ? "DMARC" : "",
  ].filter(Boolean);

  const linkFail = has(a.all, /URL shortener|raw IP address|unusual link TLD|high link density|credentials or userinfo/i);
  const ipFail = has(a.all, /DNSBL hit|IP high risk|Tor exit/i);
  const ipWarn = has(a.all, /IP elevated risk/i);
  const hasUrls = (parsed.urls || []).length > 0;
  const hasIps = (parsed.ips || []).length > 0;
  const lookalike = domainIntel?.lookalike;
  const lookalikeHit = Boolean(lookalike?.suspect) || has(a.all, /possible typosquat/i);
  const attach = parsed.attachments || { names: [], risky: [], pdfs: [], hasAttach: false };
  const pathMismatch = has(a.all, /header path domains differ/i);
  const fromMissing = has(a.all, /From domain missing/i);
  const paths = parsed.pathDomains || {};
  const pathLabel = `From: ${paths.from || "(missing)"} · Reply-To: ${paths.replyTo || "—"} · Return-Path: ${paths.returnPath || "—"}`;

  const checks = [
    mkCheck("input", "Input shape (headers / body / both)",
      parsed.inputKind === "full" ? "pass" : "warn",
      parsed.inputKind === "full" ? "Full message detected"
        : parsed.inputKind === "headers" ? "Headers only — body scans limited"
          : "Body only — header verification skipped; wording / links / IPs still scanned",
      null),
    mkCheck("squat", "Domain squatting / lookalike",
      !hasSender ? "na"
        : (parsed.squat?.suspect || lookalikeHit) ? "fail"
          : parsed.freeMail ? "na"
            : parsed.squat?.noBaseline && !lookalikeHit ? "warn"
              : "pass",
      !hasSender ? "No sender address in this paste — lookalike check skipped"
        : parsed.squat?.suspect ? parsed.squat.note
          : lookalikeHit
            ? (lookalike?.note || a.all.find((x) => /possible typosquat/i.test(x)) || "One-edit neighbor domain already accepts mail")
            : parsed.freeMail ? "Free-mail — lookalike check does not apply"
              : parsed.squat?.noBaseline
                ? "No expected company typed — we still probe one-edit neighbor domains via DNS; type the company name for a stronger check"
                : "No close lookalike vs company / expected domains, and no live one-edit neighbor",
      q.squat || q.from),
    mkCheck("path", "From / Reply-To / Return-Path agree",
      !hasSender && !paths.replyTo && !paths.returnPath ? "na"
        : pathMismatch || fromMissing ? "warn"
          : (paths.replyTo || paths.returnPath) ? "pass" : "na",
      !hasSender && !paths.replyTo && !paths.returnPath ? "No sender domain in this paste"
        : fromMissing
          ? `From domain could not be read — ${pathLabel}. Age and DNS use Reply-To when present.`
          : pathMismatch
            ? `Domains differ — ${pathLabel}`
            : (paths.replyTo || paths.returnPath)
              ? "From / Reply-To / Return-Path use the same domain"
              : "Skipped — no Reply-To or Return-Path in this paste",
      q.path || q.from),
    mkCheck("expected", "Sender matches expected employer domains",
      !hasSender || parsed.postingDomainMatch == null ? "na"
        : parsed.postingDomainMatch ? "pass" : "fail",
      !hasSender ? "No sender domain to compare"
        : parsed.postingDomainMatch == null
          ? "No expected employer domains provided (optional — attach from a job, or type the company above)"
          : parsed.postingDomainMatch ? "Matches an expected contact domain"
            : "Not found among expected domains",
      parsed.postingDomainMatch == null ? null : q.from),
    mkCheck("align", "Company name aligns with sender domain",
      !hasSender || !parsed.userCompany ? "na"
        : parsed.align?.ok === true ? "pass"
          : parsed.align?.ok === false ? "fail" : "na",
      !hasSender ? "No sender domain in this paste"
        : !parsed.userCompany
          ? "No expected company typed — optional field enables this check"
          : parsed.align?.note || "",
      parsed.userCompany ? q.from : null),
    mkCheck("pivot", "Not a free-mail corporate pivot",
      !hasSender ? "na"
        : parsed.freeMailPivot ? "fail"
          : parsed.freeMail ? "warn" : "pass",
      !hasSender ? "No sender address — free-mail pivot check skipped"
        : parsed.freeMailPivot
          ? "Personal free-mail still claims the company or a recruiting role — high risk even if SPF/DKIM pass"
          : parsed.freeMail ? "Free-mail sender; confirm it is a known person, not “HR”"
            : "Sender uses an organizational domain",
      q.pivot || q.freemail || q.from),
    mkCheck("auth-header", "Header SPF / DKIM / DMARC",
      headerAuthFail ? "fail"
        : headerAuthReported ? "warn" : "na",
      headerAuthFail
        ? "Your inbox marked SPF, DKIM, or DMARC as failed — the message may be forged"
        : headerAuthReported
          ? "Authentication results were reported in pasted headers, but the receiving mail server is not yet trusted by this checker"
          : bodyOnly
            ? "Skipped — paste the email headers (or full .eml) to check SPF / DKIM / DMARC stamps"
            : "No Authentication-Results header found in this paste",
      q["auth-header"]),
    mkCheck("dns", "DNS MX / SPF / DMARC published",
      !hasSender || parsed.freeMail ? "na"
        : dnsNoMx ? "fail"
          : dnsComplete ? "pass" : "warn",
      !hasSender ? "Skipped — no sender domain to look up"
        : parsed.freeMail ? "Skipped — free-mail providers always have MX; that does not prove employer identity"
          : dnsNoMx
            ? `No mail (MX) records for ${parsed.domain} — unusual for a real employer domain`
            : dnsComplete
              ? `MX, SPF, and DMARC records are published for ${parsed.domain}`
              : dnsMissing.length
                ? `Incomplete mail DNS for ${parsed.domain}: missing ${dnsMissing.join(" and ")}`
                : "DNS lookup incomplete",
      q.from),
    mkCheck("age", "Domain age (RDAP)",
      !hasSender || parsed.freeMail ? "na"
        : ageDays == null ? "warn"
          : ageDays < 30 ? "fail"
            : ageDays < 180 ? "warn" : "pass",
      !hasSender ? "Skipped — no sender domain in this paste"
        : parsed.freeMail ? "Skipped — free-mail domains are not employer domains"
          : ageDays == null
            ? (fromMissing
              ? `From domain missing; could not confirm age for Reply-To domain ${parsed.domain}`
              : `Could not confirm registration age for ${parsed.domain} (RDAP unavailable or date not published)`)
            : ageDays < 30 ? `Very new domain ${parsed.domain} (${ageDays} days old) — common with throwaway scam sites`
              : ageDays < 180 ? `Young domain ${parsed.domain} (${ageDays} days old) — treat as elevated risk`
                : `Established domain ${parsed.domain} (~${Math.round(ageDays / 365)} years)`,
      q.from),
    mkCheck("hidden", "Hidden / invisible characters",
      parsed.hiddenCount ? "fail" : "pass",
      parsed.hiddenCount
        ? `${parsed.hiddenCount} zero-width, bidi, or soft-hyphen characters found`
        : "No zero-width / bidi override tricks detected",
      q.hidden),
    mkCheck("attach", "Attachments",
      !attach.hasAttach ? "na"
        : attach.risky?.length ? "fail" : "warn",
      !attach.hasAttach ? "Skipped — no MIME attachments found in this paste"
        : attach.risky?.length
          ? `High-risk attachment type: ${attach.risky.slice(0, 3).join(", ")} — do not open`
          : attach.pdfs?.length
            ? `PDF attached (${attach.pdfs.slice(0, 3).join(", ")}) — common in recruiting, but also used to hide malware; open only if you trust the sender`
            : `Attachment(s): ${attach.names.slice(0, 3).join(", ")}`,
      q.attach),
    mkCheck("links", "Suspicious links",
      linkFail ? "fail" : hasUrls ? "pass" : "na",
      linkFail ? "Shorteners, IP URLs, odd TLDs, or credentialed URLs found"
        : hasUrls ? "Links found; none matched common red-flag patterns"
          : "Skipped — no links found in this paste",
      q.links),
    mkCheck("ips", "IP reputation (DNSBL / Tor)",
      ipFail ? "fail" : ipWarn ? "warn" : hasIps ? "pass" : "na",
      ipFail || ipWarn
        ? (ipNotes.join("; ") || "IP reputation concern")
        : hasIps ? (ipNotes.join("; ") || "Public IPs found; none listed on queried blocklists")
          : "Skipped — no public IP addresses found in this paste",
      q.ips),
    mkCheck("scam", "Scam-language scan",
      has(a.all, /scam-like/i) ? "fail" : "pass",
      has(a.all, /scam-like/i)
        ? `Suspicious language found: “${(q.scam?.phrases || [q.scam?.match]).filter(Boolean).slice(0, 4).join("”, “")}”`
        : "No listed scam phrases found",
      q.scam ? { ...q.scam, phrases: q.scam.phrases || (q.scam.match ? [q.scam.match] : []) } : null),
  ];

  const trust = computeTrust({ ...a, checks, inputKind: parsed.inputKind, headerAuthKnown });

  return {
    id: fingerprint, from: parsed.from, domain: parsed.domain, subject: parsed.subject, sentAt: parsed.sentAt,
    company: parsed.company || "",
    flags: parsed.flags.slice(0, 16),
    authScore: auth?.score ?? null,
    authSignals: (auth?.signals || []).map((s) => s.text || String(s)).slice(0, 8),
    intelSignals: flattenIntel(intel, { senderDomain: parsed.domain }).slice(0, 8),
    checks, relation: a.relation, security: a.security, recommendation: a.recommendation,
    communityWeight: a.communityWeight, tone: a.tone,
    trust,
    squat: parsed.squat?.suspect || false,
    freeMailPivot: Boolean(parsed.freeMailPivot),
    inputKind: parsed.inputKind,
    pathDomains: parsed.pathDomains || null,
    preview: (parsed.preview || "").slice(0, 3500),
    urls: (parsed.urls || []).slice(0, 12),
    ips: (parsed.ips || []).slice(0, 8),
    attachments: (parsed.attachments?.names || []).slice(0, 8),
    at: new Date().toISOString(),
    applied: false,
    shared: false,
    dnsError: dnsError || null,
  };
}

/**
 * Strict local-history shape. Message text, addresses, subjects, excerpts, and
 * detailed checks stay in memory and are never written to localStorage.
 */
export function persistableMailSummary(evidence) {
  if (!evidence || typeof evidence !== "object") return null;
  return {
    id: String(evidence.id || "").slice(0, 64),
    domain: String(evidence.domain || "").slice(0, 200),
    relation: Number.isFinite(evidence.relation) ? evidence.relation : 0,
    security: Number.isFinite(evidence.security) ? evidence.security : 0,
    recommendation: String(evidence.recommendation || "review").slice(0, 16),
    communityWeight: Number.isFinite(evidence.communityWeight) ? evidence.communityWeight : 0,
    tone: String(evidence.tone || "mid").slice(0, 8),
    trust: Number.isFinite(evidence.trust) ? evidence.trust : 0,
    squat: Boolean(evidence.squat),
    freeMailPivot: Boolean(evidence.freeMailPivot),
    inputKind: String(evidence.inputKind || "").slice(0, 16),
    at: String(evidence.at || "").slice(0, 40),
    applied: Boolean(evidence.applied),
    shared: Boolean(evidence.shared),
    dnsError: evidence.dnsError ? "lookup_unavailable" : null,
  };
}

/** 0 = do not trust · 100 = looks trustworthy. Color-coded in the UI. */
function computeTrust({ recommendation, security, relation, checks, inputKind }) {
  let score = 58;
  score += Math.round((security || 0) / 2.5);
  score += Math.round(((relation || 50) - 50) / 4);
  const fails = (checks || []).filter((c) => c.state === "fail").length;
  const warns = (checks || []).filter((c) => c.state === "warn").length;
  score -= fails * 12;
  score -= warns * 4;
  if (recommendation === "scam") score = Math.min(score, 28);
  if (recommendation === "attach") score = Math.max(score, 68);
  if (recommendation === "discard") score = Math.min(score, 45);
  // Body-only pastes cannot earn a top trust score — key stamps were not available.
  if (inputKind === "body") score = Math.min(score, 62);
  if (inputKind === "headers") score = Math.min(score, 85);
  return clamp(Math.round(score), 0, 100);
}

/**
 * One-shot pipeline for board + standalone UIs.
 * @param {string} text
 * @param {{company?: string, title?: string, knownDomains?: string[], checkUrl?: string, intelUrl?: string, onProgress?: Function}} ctx
 */
export async function analyzeMail(text, ctx = {}) {
  const company = ctx.company || "";
  const known = ctx.knownDomains || [];
  const parsed = parseMail(text, company, known, ctx.title || "");
  if (typeof ctx.onProgress === "function") {
    ctx.onProgress(mailEvidence(parsed, null, null, "pending", null));
  }
  let auth = null;
  let intel = null;
  let dnsError = null;
  try {
    // Only enrich real signals: sender domain (if org), URL hosts when links exist, and IPs.
    const intelDomains = [];
    if (parsed.domain && !FREE.has(parsed.domain)) intelDomains.push(parsed.domain);
    for (const u of parsed.urls || []) {
      try {
        const host = new URL(u).hostname.toLowerCase().replace(/^www\./, "");
        if (host && !FREE.has(host) && !intelDomains.includes(host)) intelDomains.push(host);
      } catch { /* ignore */ }
    }
    if (intelDomains.length || (parsed.ips || []).length) {
      intel = await fetchMailIntel(
        intelDomains.slice(0, 6), parsed.ips || [], ctx.intelUrl || "/api/public/mail-intel",
      );
      auth = (intel.domains || []).find((d) => d.domain === parsed.domain) || null;
    } else if (parsed.domain && !FREE.has(parsed.domain)) {
      auth = await fetchMailAuth(parsed.domain, ctx.checkUrl || "/api/public/mail-check");
    }
  } catch {
    dnsError = "Server intel unreachable — local header / content flags only";
    try {
      if (parsed.domain && !FREE.has(parsed.domain)) {
        auth = await fetchMailAuth(parsed.domain, ctx.checkUrl || "/api/public/mail-check");
      }
    } catch { /* keep local-only */ }
  }
  const fingerprint = await mailFingerprint(text);
  return mailEvidence(parsed, auth, dnsError, fingerprint, intel);
}

const RECOMMEND = {
  attach: {
    job: ["Looks OK to attach", "Sender seems related and we did not find major red flags."],
    solo: ["Looks relatively safe", "No major lookalike, scam-language, or auth failures stood out — still verify the employer out-of-band if unsure."],
  },
  scam: {
    job: ["Treat as high risk", "Lookalike sender, free-mail “HR” pivot, scam wording, or forged-mail stamps."],
    solo: ["Treat as high risk", "Something about the sender, wording, links, or mail stamps looks like a common recruiting scam."],
  },
  discard: {
    job: ["Probably unrelated", "This message does not look connected enough to this job."],
    solo: ["Probably not that employer", "The sender does not line up with the company you expected."],
  },
  review: {
    job: ["Needs a closer look", "Signals conflict or are incomplete."],
    solo: ["Needs a closer look", "Some checks passed and others need more info (often: paste full headers too)."],
  },
};

/**
 * Lay-person topics — one row per major check surface so the UI shows the full
 * sophistication of mailEvidence() (14 technical checks), not a 5-bucket summary.
 * N/A rows stay visible but greyed/disabled when the paste cannot support that check.
 */
const TOPICS = [
  {
    key: "paste",
    title: "Paste completeness",
    ok: "Full message (headers + body) detected.",
    bad: "Paste shape blocks some checks.",
    caution: "Headers-only or body-only — some checks are limited.",
    skip: "Skipped — empty paste.",
    help: "Full .eml / headers+body unlocks SPF/DKIM/DMARC stamps and stronger sender checks.",
    checks: ["input"],
  },
  {
    key: "path",
    title: "From / Reply-To / Return-Path",
    ok: "Header path domains agree.",
    bad: "Header path domains conflict.",
    caution: "From / Reply-To / Return-Path domains differ or From is incomplete.",
    skip: "Skipped — no path domains in this paste.",
    help: "Recruiting mules often keep a familiar From display while routing replies elsewhere.",
    checks: ["path"],
  },
  {
    key: "pivot",
    title: "Free-mail corporate pivot",
    ok: "Sender uses an organizational domain.",
    bad: "Personal free-mail claiming to be company HR / recruiting.",
    caution: "Free-mail sender — confirm it is a known person.",
    skip: "Skipped — no sender address.",
    help: "SPF can pass for gmail.com while the display name pretends to be an employer.",
    checks: ["pivot"],
  },
  {
    key: "squat",
    title: "Lookalike / typosquat domain",
    ok: "No close lookalike vs company or live one-edit neighbors.",
    bad: "Sender domain looks like a typosquat or live neighbor brand.",
    caution: "Lookalike check is weak without an expected company name.",
    skip: "Skipped — no sender domain (or free-mail).",
    help: "Off-by-one vs a typed company, plus DNS probes for one-edit neighbor domains that already accept mail.",
    checks: ["squat"],
  },
  {
    key: "employer",
    title: "Matches expected employer",
    ok: "Sender lines up with the expected company / domains.",
    bad: "Sender does not match the expected employer.",
    caution: "Could only partly compare to an expected employer.",
    skip: "Skipped — type an expected company (optional) to enable this.",
    help: "Uses the optional company field and any job-linked contact domains.",
    checks: ["expected", "align"],
  },
  {
    key: "auth",
    title: "SPF / DKIM / DMARC stamps",
    ok: "Inbox security stamps look OK.",
    bad: "A security stamp failed — the message may be forged.",
    caution: "Auth stamps only partly available.",
    skip: "Skipped — paste full headers for Authentication-Results.",
    help: "Wax-seal style checks from your inbox. Pass ≠ proof of who the person claims to be.",
    checks: ["auth-header"],
  },
  {
    key: "dns",
    title: "DNS MX / SPF / DMARC published",
    ok: "Sender domain publishes normal mail DNS.",
    bad: "Sender domain lacks mail (MX) records.",
    caution: "DNS mail lookup incomplete.",
    skip: "Skipped — no org sender domain to look up.",
    help: "Server-side MX/SPF/DMARC publication check (domain only — never the message body).",
    checks: ["dns"],
  },
  {
    key: "age",
    title: "Sender domain age",
    ok: "Sender domain has been around for a while.",
    bad: "Very new domain — common with throwaway scam sites.",
    caution: "Registration age could not be confirmed cleanly.",
    skip: "Skipped — no org sender domain (free-mail is not aged).",
    help: "RDAP registration age when published. Free-mail providers are skipped on purpose.",
    checks: ["age"],
  },
  {
    key: "scam",
    title: "Scam-language scan",
    ok: "No listed scam phrases found.",
    bad: "Urgent payment / fee / “hired immediately” style language.",
    caution: "Wording needs a closer look.",
    skip: "Skipped — no message text to scan.",
    help: "Phrase list aimed at recruiting / payment scams (fees, wire, crypto, WhatsApp-only, etc.).",
    checks: ["scam"],
  },
  {
    key: "hidden",
    title: "Hidden / invisible characters",
    ok: "No zero-width or bidi override tricks.",
    bad: "Zero-width, bidi, or soft-hyphen tricks found.",
    caution: "Unusual invisible characters need review.",
    skip: "Skipped — nothing to scan.",
    help: "Catches characters used to hide payloads or confuse filters (OWASP/NIST-adjacent).",
    checks: ["hidden"],
  },
  {
    key: "attach",
    title: "Attachments",
    ok: "No attachments in this paste.",
    bad: "High-risk attachment type (do not open).",
    caution: "Attachment present (PDF/other) — open only if you trust the sender.",
    skip: "Skipped — no MIME attachments found.",
    help: "Flags exe/js/macro-ish types hard; PDFs are caution because they are common in both recruiting and malware.",
    checks: ["attach"],
  },
  {
    key: "links",
    title: "Suspicious links",
    ok: "Links found; none matched common red-flag patterns.",
    bad: "Shorteners, IP URLs, odd TLDs, or credentialed URLs.",
    caution: "A link needs a closer look.",
    skip: "Skipped — no links in this paste.",
    help: "Shorteners, raw IP links, odd TLDs, and many off-domain links.",
    checks: ["links"],
  },
  {
    key: "ips",
    title: "IP reputation",
    ok: "Public IPs found; none listed on queried blocklists.",
    bad: "DNSBL / Tor / high-risk IP signals.",
    caution: "IP reputation elevated or incomplete.",
    skip: "Skipped — no public IPs in this paste.",
    help: "Server-side DNSBL / Tor checks on extracted public IPs only.",
    checks: ["ips"],
  },
];

/** Severity 3 = most serious · used for sort order and red intensity. */
const CHECK_SEV = {
  squat: 3, pivot: 3, scam: 3, "auth-header": 3, attach: 3,
  links: 2, ips: 2, align: 2, age: 2, hidden: 2, path: 2,
  expected: 1, dns: 1, input: 1,
};

function topicCards(evidence) {
  const byId = Object.fromEntries((evidence.checks || []).map((c) => [c.id, c]));
  const cards = TOPICS.map((topic) => {
    const items = topic.checks.map((id) => byId[id]).filter(Boolean);
    if (!items.length) return null;
    const actionable = items.filter((c) => c.state !== "na");
    let state = "na";
    if (actionable.some((c) => c.state === "fail")) state = "fail";
    else if (actionable.some((c) => c.state === "warn")) state = "warn";
    else if (actionable.some((c) => c.state === "pass")) state = "pass";
    const pool = (state === "na" ? items : actionable.filter((c) => c.state === state));
    const worst = pool.find((c) => c.quote || c.match) || pool[0] || items[0];
    const sev = Math.max(0, ...actionable
      .filter((c) => c.state === "fail" || c.state === "warn")
      .map((c) => CHECK_SEV[c.id] || 1));
    // Prefer the check's concrete detail (e.g. free-mail age skip) over generic topic copy.
    const plain = state === "pass" ? (worst?.detail || topic.ok)
      : state === "na" ? (worst?.detail || topic.skip)
        : (worst?.detail || (state === "fail" ? topic.bad : topic.caution));
    return {
      key: topic.key,
      title: topic.title,
      state,
      sev: state === "fail" ? sev || 2 : state === "warn" ? Math.max(1, sev) : 0,
      plain,
      help: topic.help || null,
      quote: worst?.quote || null,
      match: worst?.match || null,
      where: worst?.where || null,
      focusId: worst?.id || topic.checks[0],
      applicable: state !== "na",
      domain: evidence.domain || null,
      pathDomains: evidence.pathDomains || null,
      tech: items.map((c) => ({
        id: c.id,
        label: c.label,
        state: c.state,
        detail: c.detail,
        quote: c.quote,
        match: c.match,
        phrases: c.phrases || null,
      })),
      phrases: worst?.phrases || null,
    };
  }).filter(Boolean);

  // Always keep N/A topics visible but stacked at the bottom (greyscale).
  const rank = { fail: 0, warn: 1, pass: 2, na: 3 };
  cards.sort((a, b) => (rank[a.state] - rank[b.state]) || (b.sev - a.sev) || a.title.localeCompare(b.title));
  return cards;
}

/** Public helper for UIs that highlight message excerpts from a topic key. */
export function mailTopics(evidence) {
  return evidence ? topicCards(evidence) : [];
}

/** Highlight one or more needles inside the full read-only message. */
export function highlightMessage(text, active) {
  const src = unglueHeaders(String(text || ""));
  if (!src) return `<p class="fine">Paste an email to see it here.</p>`;
  if (!active || active.state === "na" || !active.applicable) {
    return `<pre class="mail-view-pre">${esc(src.slice(0, 20000))}</pre>
      <p class="fine mail-view-note">This check did not apply to your paste — nothing to highlight.</p>`;
  }
  // Prefer scam phrases / short pins over long quote snippets that can span glued headers.
  const phraseLists = [
    ...(active.phrases || []),
    ...((active.tech || []).flatMap((t) => t.phrases || [])),
  ];
  const needles = [...phraseLists, active.match, ...(active.tech || []).map((t) => t.match),
    active.quote, ...(active.tech || []).map((t) => t.quote)]
    .filter(Boolean)
    .map((n) => String(n))
    .filter((n) => n.length > 0 && n.length <= 160);
  // Dedupe, keep shorter pins first, then paint every hit.
  const uniq = [];
  const seen = new Set();
  for (const n of needles.sort((a, b) => a.length - b.length)) {
    const k = n.toLowerCase();
    if (seen.has(k)) continue;
    seen.add(k);
    uniq.push(n);
  }
  const ranges = [];
  for (const n of uniq) {
    const lower = src.toLowerCase();
    const needle = n.toLowerCase();
    let from = 0;
    while (from < lower.length) {
      const i = lower.indexOf(needle, from);
      if (i < 0) break;
      ranges.push([i, i + n.length]);
      from = i + Math.max(1, n.length);
      if (ranges.length >= 24) break;
    }
    if (ranges.length >= 24) break;
  }
  ranges.sort((a, b) => a[0] - b[0] || b[1] - a[1]);
  // Merge overlaps so nested highlights stay valid HTML.
  const merged = [];
  for (const r of ranges) {
    const prev = merged[merged.length - 1];
    if (prev && r[0] <= prev[1]) prev[1] = Math.max(prev[1], r[1]);
    else merged.push([...r]);
  }
  if (!merged.length) {
    return `<pre class="mail-view-pre">${esc(src.slice(0, 20000))}</pre>
      ${active.quote ? `<p class="mail-quote-callout"><b>Related excerpt</b><br>${esc(active.quote)}</p>`
        : `<p class="fine mail-view-note">Could not pin this finding to a specific line — open Learn more for the phrase list.</p>`}`;
  }
  let html = "";
  let cursor = 0;
  const clipped = src.slice(0, 20000);
  for (let i = 0; i < merged.length; i += 1) {
    const [a, b] = merged[i];
    if (a >= clipped.length) break;
    const end = Math.min(b, clipped.length);
    html += esc(clipped.slice(cursor, a));
    html += `<mark class="mail-hit"${i === 0 ? ' id="mailHit"' : ""}>${esc(clipped.slice(a, end))}</mark>`;
    cursor = end;
  }
  html += esc(clipped.slice(cursor));
  return `<pre class="mail-view-pre">${html}</pre>`;
}

function trustTone(score) {
  if (score >= 70) return "ok";
  if (score >= 45) return "caution";
  return "bad";
}

function trustMeterHtml(trust) {
  const score = Number.isFinite(trust) ? trust : 50;
  const tone = trustTone(score);
  const label = score >= 70 ? "Higher trust" : score >= 45 ? "Mixed / incomplete" : "Low trust";
  return `<div class="mail-trust ${tone}" role="meter" aria-valuenow="${score}" aria-valuemin="0" aria-valuemax="100" aria-label="Trust score ${score} of 100">
    <div class="mail-trust-head"><span>Trust</span><strong>${score}/100</strong><span class="mail-trust-label">${label}</span></div>
    <div class="mail-trust-track"><span style="width:${score}%"></span></div>
  </div>`;
}

/**
 * Compact results for the job-board pane (same topics, no giant layout).
 */
export function mailHtml(evidence, opts = {}) {
  if (!evidence) return "";
  const mode = opts.mode === "standalone" ? "solo" : "job";
  const rec = (RECOMMEND[evidence.recommendation] || RECOMMEND.review)[mode];
  const topics = topicCards(evidence);
  const activeKey = opts.activeTopic
    || topics.find((t) => t.focusId === opts.activeCheckId)?.key
    || topics.find((t) => t.state === "fail")?.key
    || topics.find((t) => t.state === "warn")?.key
    || topics.find((t) => t.state === "pass")?.key
    || topics[0]?.key;
  const active = topics.find((t) => t.key === activeKey) || null;

  const cards = topics.map((t) => {
    const on = t.key === activeKey ? " on" : "";
    const tone = t.state === "fail" ? "bad" : t.state === "warn" ? "caution" : t.state === "na" ? "na" : "ok";
    return `<button type="button" class="mail-topic ${tone}${on}" data-mail-focus="${esc(t.focusId)}" data-mail-topic="${esc(t.key)}" aria-pressed="${t.key === activeKey}" ${t.state === "na" ? "disabled" : ""}>
      <span class="mail-topic-dot" aria-hidden="true"></span>
      <span class="mail-topic-text">
        <b>${esc(t.title)}</b>
        <small>${esc(t.plain)}</small>
      </span>
    </button>`;
  }).join("");

  const tech = active && active.state !== "na"
    ? `<details class="mail-tech"><summary>Technical details</summary>
        <ul>${(active.tech || []).map((c) =>
          `<li class="${esc(c.state)}"><b>${esc(c.label)}</b> — ${esc(c.detail || "")}${
            c.quote ? `<br><em>“${esc(c.quote)}”</em>` : ""
          }</li>`).join("")}
        </ul>
        ${active.help ? `<p class="fine">${esc(active.help)}</p>` : ""}
      </details>`
    : "";

  const eligible = evidence.communityWeight !== 0;
  let actions = "";
  if (mode === "job") {
    const applyBtn = !evidence.applied && evidence.recommendation !== "discard"
      ? `<button type="button" class="btn ghost" data-mail-apply="${esc(evidence.id)}">Apply${
        eligible ? " locally + to community trust" : " locally only"}</button>` : "";
    const status = evidence.shared ? "Applied and shared as bounded community evidence"
      : evidence.applied ? "Applied locally; community trust unchanged" : "Not applied";
    actions = `<p class="fine">${esc(status)}</p>
      <p class="mail-actions">${applyBtn}
        <button type="button" class="btn ghost" data-mail-clear="${esc(evidence.id)}">Discard</button></p>`;
  }

  return `<div class="card mail-check ${evidence.tone || "mid"}" data-mail-card="${esc(evidence.id)}">
    <h3>${esc(rec[0])}</h3>
    <p>${esc(rec[1])}</p>
    ${trustMeterHtml(evidence.trust)}
    <div class="mail-topics">${cards}</div>
    ${tech}
    ${actions}
  </div>`;
}

function domainFaceHtml(domain) {
  if (!domain) return "";
  // Letter-spaced monospace so off-by-one typos are easy to spot by eye.
  const glyphs = [...String(domain)].map((ch) =>
    `<span class="mail-glyph">${ch === " " ? "&nbsp;" : esc(ch)}</span>`).join("");
  return `<p class="mail-domain-face" title="${esc(domain)}"><span class="mail-domain-label">Sender domain</span> ${glyphs}</p>`;
}

function pathCompareHtml(paths) {
  if (!paths) return "";
  const row = (label, val, empty = "—") =>
    `<div><span>${esc(label)}</span> <code>${esc(val || empty)}</code></div>`;
  return `<div class="mail-path-compare">
    ${row("From", paths.from, "(missing)")}
    ${row("Reply-To", paths.replyTo)}
    ${row("Return-Path", paths.returnPath)}
  </div>`;
}

/** Findings panel HTML for the standalone results stage. */
export function mailFindingsHtml(evidence, opts = {}) {
  if (!evidence) {
    return `<div class="mail-findings-empty">
      <p>Results appear here after you check an email.</p>
    </div>`;
  }
  const rec = (RECOMMEND[evidence.recommendation] || RECOMMEND.review).solo;
  const topics = topicCards(evidence);
  const activeKey = opts.activeTopic
    || topics.find((t) => t.state === "fail")?.key
    || topics.find((t) => t.state === "warn")?.key
    || topics.find((t) => t.state === "pass")?.key
    || topics[0]?.key;
  const expandedKey = opts.expandedTopic || null;
  const tone = trustTone(evidence.trust ?? 50);

  const cards = topics.map((t) => {
    const on = t.key === activeKey ? " on" : "";
    const open = t.key === expandedKey ? " is-open" : "";
    const tTone = t.state === "fail"
      ? (t.sev >= 3 ? "sev-high" : t.sev >= 2 ? "sev-mid" : "sev-low")
      : t.state === "warn" ? "caution" : t.state === "na" ? "na" : "ok";
    const label = t.state === "fail" ? "Concern" : t.state === "warn" ? "Check" : t.state === "na" ? "N/A" : "OK";
    const learn = t.state === "na" ? `<span class="mail-learn-spacer" aria-hidden="true"></span>`
      : `<button type="button" class="btn ghost mail-learn" data-mail-learn="${esc(t.key)}" aria-expanded="${t.key === expandedKey}">${
        t.key === expandedKey ? "Hide" : "Details"
      }</button>`;
    const pathExtra = t.key === "path"
      ? `${domainFaceHtml(t.domain || evidence.domain)}${pathCompareHtml(t.pathDomains || evidence.pathDomains)}`
      : "";
    const detail = t.key === expandedKey
      ? `<div class="mail-topic-detail">
          ${t.help ? `<p>${esc(t.help)}</p>` : ""}
          ${pathExtra}
          <ul>${(t.tech || []).map((c) =>
            `<li class="${esc(c.state)}"><b>${esc(c.label)}</b><br>${esc(c.detail || "")}${
              (c.phrases || []).length ? `<br><em>Triggered: “${esc(c.phrases.slice(0, 5).join("”, “"))}”</em>`
                : c.quote ? `<br><em>“${esc(c.quote)}”</em>` : ""
            }</li>`).join("")}
          </ul>
        </div>`
      : "";
    return `<div class="mail-topic-wrap ${tTone}${on}${open}">
      <div class="mail-topic-row">
        <button type="button" class="mail-topic" data-mail-topic="${esc(t.key)}" data-mail-focus="${esc(t.focusId)}" aria-pressed="${t.key === activeKey}" ${t.state === "na" ? "disabled" : ""}>
          <span class="mail-topic-badge">${label}</span>
          <span class="mail-topic-text">
            <b>${esc(t.title)}</b>
            <small>${esc(t.plain)}</small>
          </span>
        </button>
        ${learn}
      </div>
      ${detail}
    </div>`;
  }).join("");

  return `<div class="mail-findings-inner">
    <header class="mail-verdict ${tone}">
      <h3>${esc(rec[0])}</h3>
      <p>${esc(rec[1])}</p>
      ${trustMeterHtml(evidence.trust)}
    </header>
    <div class="mail-topics" role="list">${cards}</div>
    <p class="fine mail-findings-hint">Tap a row to highlight in the email. Details opens the technical check.</p>
    ${evidence.inputKind === "body" ? `<p class="fine">Tip: paste the full email (with headers) for authentication stamps and a stronger sender check.</p>` : ""}
    ${evidence.dnsError ? `<p class="fine warn">${esc(evidence.dnsError)}</p>` : ""}
  </div>`;
}

