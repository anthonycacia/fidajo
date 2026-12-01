# Fidajo app

Start with the root [README.md](../README.md) — quick start, resume file, and LLM IP / fallback.

| Path | Role |
|------|------|
| `profile/master_resume.yaml` | **Your** resume (from `master_resume.example.yaml`) |
| `profile/preferences.yaml` | Titles, sources, `model.base_url` (+ optional `fallback`) |
| `scripts/ui.py` | Web UI — board at `/`, Prepare at `/prepare` |
| `scripts/run_nightly.py` | Fetch → filter → LLM tailor |
| `scripts/adhoc_prepare.py` | Prepare Documents backend |
| `state/jobs.db` | Local SQLite (gitignored) |
| `output/` | Tailored docs (gitignored) |

```bash
.venv/bin/python scripts/run_nightly.py --dry-run
.venv/bin/python scripts/run_nightly.py
```

Retention: `queue_max_age_days` (default 14), `job_retention_days` (default 45).
