"""Typosquat neighbor helpers used by mail intel."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from trust import _typo_neighbor_labels, domain_squat  # noqa: E402


def test_vsofts_deletion_neighbor():
    # Extra "s" squat: deleting one character yields the real brand label.
    nbs = _typo_neighbor_labels("vsoftsconsulting")
    assert "vsoftconsulting" in nbs


def test_domain_squat_with_company_baseline():
    hit = domain_squat("VSoft Consulting", "vsoftconsulting.com")
    assert hit["suspect"] is True
    assert hit["found"] == "vsoftsconsulting"


def test_domain_squat_no_baseline_not_false_pass():
    miss = domain_squat("", "vsoftsconsulting.com")
    assert miss.get("noBaseline") is True
    assert miss["suspect"] is False
