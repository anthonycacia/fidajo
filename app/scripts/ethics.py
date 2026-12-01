"""Values analysis: which ethical dimensions a posting touches, and on what evidence.

The taxonomy (shared/values.json) holds public keyword lists only, so the browser reads the same
file for labels. Every dimension is bipolar: a score runs from -100 (opposed to the value) to +100
(aligned). What to do with a score (UI Lift / Hide → prefs seek / avoid) is the visitor's
choice and is applied in the browser; the catalog carries evidence, never a verdict.

BDS targets (shared/bds-targets.json) match on company name only — never JD body — so phrases like
"google docs experience" cannot flag an unrelated employer.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAXONOMY = ROOT / "shared" / "values.json"
BDS_TARGETS = ROOT / "shared" / "bds-targets.json"
# Evidence sources as (weight, cap on the net phrase count). Who the employer is decides: its
# name/title and its encyclopedia entry carry weight. The posting body is supporting evidence only
# (net capped at +/-1) because it also mentions customers, candidate backgrounds and boilerplate:
# a geothermal firm wants "oil and gas drilling experience" and a security vendor protects
# "oil & gas networks" without either being a fossil-fuel employer.
NAME, INTEL, BODY = (3, None), (2, None), (1, 1)
JD_CHARS = 20_000  # postings are capped at ~40k; the tail is legal boilerplate
MAX_EVIDENCE = 6  # phrases kept per side, to keep the catalog small


def _norm(text: str | None) -> str:
    """Lower-case and reduce punctuation to single spaces, so 'oil & gas' and 'e-cigarette' match plainly."""
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


@lru_cache(maxsize=1)
def dimensions() -> tuple[dict, ...]:
    """The taxonomy with compiled matchers (loaded once)."""
    def matcher(phrases: list[str]) -> re.Pattern | None:
        if not phrases:
            return None
        alt = "|".join(sorted((re.escape(_norm(p)) for p in phrases), key=len, reverse=True))
        # "(?:s|es)?" lets a singular phrase match its plural ("missile" -> "missiles").
        return re.compile(rf"\b(?P<p>{alt})(?:s|es)?\b")

    raw = json.loads(TAXONOMY.read_text(encoding="utf-8"))["dimensions"]
    return tuple({
        "key": d["key"],
        "pos": matcher(d.get("pos") or []),
        "neg": matcher(d.get("neg") or []),
    } for d in raw)


@lru_cache(maxsize=1)
def _bds_index() -> tuple[tuple[str, str], ...]:
    """(normalized alias, display label) pairs, longest first for stable matching."""
    raw = json.loads(BDS_TARGETS.read_text(encoding="utf-8"))
    pairs: list[tuple[str, str]] = []
    for t in raw.get("targets") or []:
        label = str(t.get("name") or "").strip()
        if not label:
            continue
        names = [label, *(t.get("aliases") or [])]
        for n in names:
            nn = _norm(n)
            if nn:
                pairs.append((nn, label))
    pairs.sort(key=lambda x: len(x[0]), reverse=True)
    return tuple(pairs)


@lru_cache(maxsize=1)
def _israel_signal_rx() -> re.Pattern:
    raw = json.loads(BDS_TARGETS.read_text(encoding="utf-8"))
    sigs = [_norm(s) for s in (raw.get("israelSignals") or []) if _norm(s)]
    alt = "|".join(sorted((re.escape(s) for s in sigs), key=len, reverse=True))
    return re.compile(rf"\b(?:{alt})\b")


def match_bds_company(company: str | None) -> str | None:
    """Return the canonical BDS target label if company name matches, else None."""
    hay = f" {_norm(company)} "
    if not hay.strip():
        return None
    for alias, label in _bds_index():
        if f" {alias} " in hay or hay.strip() == alias:
            return label
    return None


def _phrases(rx: re.Pattern | None, text: str) -> set[str]:
    return {m.group("p") for m in rx.finditer(text)} if rx and text else set()


def analyze(
    company: str | None,
    title: str | None,
    jd: str | None,
    intel: str | None = "",
    location: str | None = "",
) -> dict[str, list]:
    """{dimension: [score, aligned phrases, opposed phrases]} for the dimensions with any evidence.

    score = 100 * net / (|net| + 2). net counts distinct aligned minus opposed phrases: x3 in the
    employer's name/title, x2 in its encyclopedia entry, and the description contributes at most
    +/-1. So the description alone leans (+/-33) but never condemns; a name hit scores +/-60 and an
    encyclopedia hit +/-50, the level at which the browser's Hide (avoid) stance removes a posting.
    Every matched phrase is still listed as evidence.
    """
    name_text = _norm(f"{company} {title}")
    intel_text = _norm(intel)
    body_text = _norm((jd or "")[:JD_CHARS])
    loc_text = _norm(location)
    sources = ((NAME, name_text), (INTEL, intel_text), (BODY, body_text))
    out: dict[str, list] = {}
    for d in dimensions():
        net, pos_seen, neg_seen = 0, set(), set()
        for (weight, cap), text in sources:
            pos, neg = _phrases(d["pos"], text), _phrases(d["neg"], text)
            diff = len(pos) - len(neg)
            net += weight * (diff if cap is None else max(-cap, min(cap, diff)))
            pos_seen |= pos
            neg_seen |= neg
        if pos_seen or neg_seen:
            out[d["key"]] = [round(100 * net / (abs(net) + 2)),
                             sorted(pos_seen)[:MAX_EVIDENCE], sorted(neg_seen)[:MAX_EVIDENCE]]

    # BDS: company-list hit is strong opposed evidence (name-only). Israel HQ / .co.il
    # signals from location + intel stack under the same dimension (Avoid hides both).
    bds_label = match_bds_company(company)
    israel_bits = set()
    for text in (loc_text, intel_text, name_text):
        if text:
            israel_bits |= {m.group(0) for m in _israel_signal_rx().finditer(text)}
    if bds_label or israel_bits:
        score, pos, neg = out.get("bds", [0, [], []])
        if bds_label:
            neg = {*neg, bds_label.lower()}
            # Name-list hit ≈ encyclopedia-strength opposition.
            score = min(score, -60)
        if israel_bits:
            neg = {*neg, *israel_bits}
            if not bds_label:
                score = min(score, -50)
        out["bds"] = [score, pos[:MAX_EVIDENCE], sorted(neg)[:MAX_EVIDENCE]]

    return out
