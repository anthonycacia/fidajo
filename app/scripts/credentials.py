"""Load credentials from ~/.config/job-hunt/secrets.env (KEY=VALUE lines, chmod 600).

Values are returned to callers only; never log or print them.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

SECRETS_PATH = Path.home() / ".config" / "job-hunt" / "secrets.env"


def load_secrets() -> dict[str, str]:
    values: dict[str, str] = {}
    if SECRETS_PATH.exists():
        # Refuse group/world-readable files so a misconfigured chmod is caught early.
        if SECRETS_PATH.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise PermissionError(f"{SECRETS_PATH} must be chmod 600")
        for line in SECRETS_PATH.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip().strip('"').strip("'")
    values.update({
        k: v for k, v in os.environ.items()
        if k.startswith(("JOBHUNT_", "USAJOBS_", "MXTOOLS_"))
    })
    return values
