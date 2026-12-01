# Fidajo

Values-aware job board, recruiter email checks, and **local** resume/cover preparation with your own LLM.

**Hosted demo (try in the browser):** [fidajo.anthonycacia.dev](https://fidajo.anthonycacia.dev/)  
**This repo:** run your **own** Fidajo on your machine — one app, one board. No separate “public demo” vs “private” modes for you.

Nothing is ever auto-submitted to employers. Your resume and model stay on your computer.

---

## Quick start

You need **Python 3.11+**. For Prepare Documents, also install [Ollama](https://ollama.com) (or any OpenAI-compatible local server).

```bash
git clone https://github.com/anthonycacia/fidajo.git
cd fidajo

# 1) Seed profile + password (safe to re-run; won’t overwrite your edits)
./scripts/bootstrap-local.sh

# 2) Edit the seeded resume with your real experience
#    app/profile/master_resume.yaml
#    app/profile/preferences.yaml       # titles, pay, sources, model URL

# 3) Install + run
cd app
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/ui.py --host 127.0.0.1 --port 8765
```

Then open **http://127.0.0.1:8765/** and sign in (password printed by bootstrap, also in `~/.config/job-hunt/secrets.env`).

| URL | What |
|-----|------|
| `/` | Your job board |
| `/prepare` | Paste a JD → tailored resume + cover (needs LLM) |
| `/mail.html` | Recruiter email authenticity check |

---

## Enable Prepare Documents (local LLM)

```bash
ollama pull llama3.2
ollama serve   # if not already running
```

`app/profile/preferences.yaml` defaults to:

```yaml
model:
  base_url: "http://127.0.0.1:11434/v1"
  name: "llama3.2"
```

Point `base_url` / `name` at any OpenAI-compatible local server you prefer. Fidajo does not send your resume to a cloud API unless you configure that yourself.

---

## What stays on your machine

| Path | Purpose |
|------|---------|
| `app/profile/master_resume.yaml` | Your experience |
| `app/profile/preferences.yaml` | Search prefs + model |
| `app/profile/cover_letter_style.md` | Letter voice |
| `app/state/jobs.db` | Local job database |
| `app/output/` | Tailored docs |
| `~/.config/job-hunt/secrets.env` | UI password (+ optional API keys) |

Only `*.example.*` templates are committed.

---

## Optional: nightly job fetch

Enable sources in `preferences.yaml`, then:

```bash
cd app
.venv/bin/python scripts/run_nightly.py --dry-run
.venv/bin/python scripts/run_nightly.py
```

More detail: [app/README.md](app/README.md).

---

## License

MIT — see [LICENSE](LICENSE).
