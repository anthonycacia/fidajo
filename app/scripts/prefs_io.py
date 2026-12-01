"""Load profile/preferences.yaml; seed from the example on first run when possible."""
from __future__ import annotations

from pathlib import Path

import yaml


def load_preferences(root: Path) -> dict:
    """Return prefs dict. Creates preferences.yaml from the example if missing.

    Read-only environments (e.g. public demo image) fall back to the example in memory.
    """
    dest = root / "profile" / "preferences.yaml"
    example = root / "profile" / "preferences.example.yaml"
    if dest.is_file():
        return yaml.safe_load(dest.read_text())
    if not example.is_file():
        raise FileNotFoundError(
            f"missing {dest.name} and {example.name} under {root / 'profile'}"
        )
    text = example.read_text()
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text)
    except OSError:
        pass
    return yaml.safe_load(text)
