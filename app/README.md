# Fidajo app

Start with the root [README.md](../README.md).

| Path | Role |
|------|------|
| `scripts/ui.py` | Web UI — local install is one passworded board at `/` |
| `scripts/run_nightly.py` | Fetch → filter → LLM tailor |
| `scripts/adhoc_prepare.py` | Prepare Documents (paste a JD) |
| `profile/*.example.*` | Templates (bootstrap copies to live files) |
| `site/` | Hosted-demo assets on `.dev` + mail-check pages; local installs use the board at `/` |
| `shared/` | Board / scoring / mail-check client |
| `state/jobs.db` | Local SQLite (gitignored) |
| `output/` | Tailored docs (gitignored) |

Hosted demo operators set `JOBHUNT_PUBLIC_ONLY=1` (no owner board on the VPS). Laptop users leave that unset.

## Nightly pipeline

```bash
.venv/bin/python scripts/run_nightly.py --dry-run
.venv/bin/python scripts/run_nightly.py
```

Retention: `queue_max_age_days` (default 14), `job_retention_days` (default 45; keeps applied/interested).

Rules: [RULES.md](RULES.md).
