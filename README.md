# Fidajo

Your own job board, recruiter email checks, and **Prepare Documents** (resume + cover letter) using **your** LLM.

Try the hosted demo: [fidajo.anthonycacia.dev](https://fidajo.anthonycacia.dev/)  
This repo is the **single-user install** you run yourself. Nothing is auto-submitted to employers.

---

## Quick start (about 5 minutes)

**Need:** Python 3.11+ and [Ollama](https://ollama.com) (or any Ollama-compatible server).

```bash
git clone https://github.com/anthonycacia/fidajo.git
cd fidajo

./scripts/bootstrap-local.sh   # seeds profile + prints a login password

cd app
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/ui.py --host 127.0.0.1 --port 8765
```

Open **http://127.0.0.1:8765/** and sign in with the password from bootstrap  
(also saved in `~/.config/job-hunt/secrets.env`).

| URL | What you get |
|-----|----------------|
| `/` | Your job board |
| `/prepare` | Paste a job description → tailored resume + cover letter |
| `/mail.html` | Recruiter email authenticity check |

Or one-liner preview after bootstrap: `./scripts/preview-local.sh` → http://127.0.0.1:8795/

---

## 1) Your resume (master template)

Bootstrap copies the examples into live files (it will **not** overwrite edits):

| Edit this | Purpose |
|-----------|---------|
| **`app/profile/master_resume.yaml`** | Your experience — the master template Prepare uses |
| `app/profile/preferences.yaml` | Job titles, pay, sources, **and the LLM address** |
| `app/profile/cover_letter_style.md` | Tone of cover letters |

Starter templates in git (safe to leave alone):

- `app/profile/master_resume.example.yaml`
- `app/profile/preferences.example.yaml`
- `app/profile/cover_letter_style.example.md`

Put your real history in **`master_resume.yaml`**, then use `/prepare` on any job posting.

---

## 2) Plug in your LLM (local, remote GPU, CPU fallback)

Fidajo talks to an **Ollama** server. Default is this machine:

```yaml
# in app/profile/preferences.yaml
model:
  base_url: "http://127.0.0.1:11434"
  name: "llama3.2"
```

### Same machine (CPU or local GPU)

```bash
ollama pull llama3.2
ollama serve
```

Leave `base_url` as `127.0.0.1`. Ollama uses the GPU if the machine has one; otherwise it runs on CPU.

### Another machine / remote GPU (just change the IP)

On the **GPU box**:

```bash
# listen on the LAN (not only localhost)
OLLAMA_HOST=0.0.0.0:11434 ollama serve
ollama pull llama3.2
```

On your Fidajo laptop, point at that IP:

```yaml
model:
  base_url: "http://192.168.1.50:11434"   # ← your GPU box IP
  name: "llama3.2"
  num_ctx: 32768
```

### Optional: GPU first, CPU fallback

If the GPU box is off, Fidajo can fall back to a smaller model on this computer:

```yaml
model:
  base_url: "http://192.168.1.50:11434"  # primary = remote GPU
  name: "llama3.2"
  num_ctx: 32768
  fallback:
    base_url: "http://127.0.0.1:11434"   # local Ollama (CPU/GPU)
    name: "llama3.2:1b"                  # smaller model for laptop
    num_ctx: 8192
```

Pull both models where they run (`ollama pull …` on each host).  
You can paste `http://IP:11434` or `http://IP:11434/v1` — both work.

Fidajo does **not** send your resume to a cloud API unless **you** set `base_url` to one.

---

## Checklist

1. `./scripts/bootstrap-local.sh`
2. Edit `app/profile/master_resume.yaml`
3. Start Ollama (`ollama serve`) — local, or remote + set the IP in `preferences.yaml`
4. Run the UI and open `/prepare`

---

## Optional: pull jobs overnight

Turn on sources in `preferences.yaml`, then:

```bash
cd app
.venv/bin/python scripts/run_nightly.py --dry-run
.venv/bin/python scripts/run_nightly.py
```

More detail: [app/README.md](app/README.md).

---

## License

MIT — see [LICENSE](LICENSE).
