"""Minimal RSS 2.0 helpers (stdlib ElementTree only — no feedparser dependency).

Used by We Work Remotely, Remote First Jobs, and any future public job RSS sources.
Malformed feeds should fail the calling source, not the whole nightly run.
"""
from __future__ import annotations

import re
from xml.etree import ElementTree as ET

from . import http_get

# Accept RSS/Atom explicitly; some boards 406 on JSON-only Accept headers.
_RSS_ACCEPT = "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.7"

# Regional-indicator flag emoji (🇨🇦 etc.) that WWR embeds in <country>.
_FLAG = re.compile(r"[\U0001F1E0-\U0001F1FF]+")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_rss_items(xml: bytes | str) -> list[dict[str, str]]:
    """Return one dict per <item>, keys = local element names, values = text.

    Duplicate tags (e.g. multiple <category>) keep the first value; callers that
    need multiples can re-parse. CDATA and namespaces are handled by ElementTree.
    """
    root = ET.fromstring(xml)
    out: list[dict[str, str]] = []
    for el in root.iter():
        if _local(el.tag) != "item":
            continue
        fields: dict[str, str] = {}
        for child in el:
            name = _local(child.tag)
            if name in fields:
                continue
            # Prefer direct text; fall back to concatenated descendants (rare).
            text = (child.text or "").strip() or "".join(child.itertext()).strip()
            if text:
                fields[name] = text
        out.append(fields)
    return out


def fetch_rss(url: str) -> list[dict[str, str]]:
    """GET a feed URL and parse its <item> elements."""
    r = http_get(url, headers={"Accept": _RSS_ACCEPT})
    return parse_rss_items(r.content)


def split_company_colon_title(raw: str) -> tuple[str, str]:
    """WWR-style titles: 'Acme: Senior Engineer' → (Acme, Senior Engineer)."""
    company, _, title = (raw or "").partition(": ")
    if not title:
        return "", (raw or "").strip()
    return company.strip(), title.strip()


def split_title_at_company(raw: str) -> tuple[str, str]:
    """RFJ/RWFA-style titles: 'Senior Engineer at Acme' → (Acme, Senior Engineer)."""
    title, sep, company = (raw or "").rpartition(" at ")
    if not sep:
        return "", (raw or "").strip()
    return company.strip(), title.strip()


def strip_flag_emoji(s: str) -> str:
    return _FLAG.sub("", s or "").strip(" ,")
