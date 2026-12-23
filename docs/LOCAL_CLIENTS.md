# Local clients: AI visibility, Google profile and reviews

Commands run from the repo root and need Docker. Build the image once:

```bash
docker build -t brand-studio-devcontainer:latest -f .devcontainer/Dockerfile .
```

## 1. Add a client

```bash
docker run --rm -v "$PWD:/workspace" -w /workspace brand-studio-devcontainer:latest python scripts/new_client.py smile-dental
```

This creates `clients/smile-dental/` with its own `brand/`, `ops/`, `outputs/` and `.env`. Git ignores `clients/`, so back it up yourself. `aeo.json` and `gbp.json` start with example data: replace all of it.

`scripts/client.sh smile-dental <command>` runs any script with only that client's folders and keys mounted. It works with every existing script. Running a script without it uses the shared root folders. On Windows, use WSL or Git Bash.

This protects against mix-ups between clients inside the container. An AI tool working directly on your computer can still open any folder in the repo.

## 2. Add keys

Put AI engine keys in `.env.agency` at the repo root to share them across clients, or in one client's `.env`. Client keys win. Git ignores both files.

| Assistant | Key | Optional model setting |
|---|---|---|
| ChatGPT | `OPENAI_API_KEY` | `OPENAI_MODEL` |
| Gemini | `GEMINI_API_KEY` | `GEMINI_MODEL` |
| Perplexity | `PERPLEXITY_API_KEY` | `PERPLEXITY_EFFORT` |
| Claude | `ANTHROPIC_API_KEY` | `CLAUDE_MODEL` |

The default Claude model, Opus 5.6, requires 30-day data retention on your Anthropic account. No keys yet? Use the worksheet below.

## 3. Run the audit

```bash
scripts/client.sh smile-dental python scripts/aeo_audit.py prompts
```

Check the questions, then either call the engines (paid):

```bash
scripts/client.sh smile-dental python scripts/aeo_audit.py track --yes --max-cost 3
```

or make a worksheet, paste answers in by hand, and import it:

```bash
scripts/client.sh smile-dental python scripts/aeo_audit.py worksheet --engines chatgpt,gemini,ai_overview
```

```bash
scripts/client.sh smile-dental python scripts/aeo_audit.py import
```

Each run is saved in `outputs/aeo/runs/<run>/`. Send `report.html` to the client. Keep `report-internal.html` for your own fact check.

**Score, per answer:** 60 points if the business is named, up to 25 for being named first, second or third among the tracked businesses, and 15 if its website is cited. Questions that contain the business name are left out. Each assistant's score is its average, and the overall score is the average of the assistants. Failed calls are shown and never counted as zero. "Among the tracked businesses" means those in `competitors`: a rival you did not list is not counted.

**Costs:** `--max-cost` is checked after each question, so a run can go slightly over it. It only counts costs the tool can work out. Answers with unknown cost are listed separately, so also set a spending limit with each provider. `aeo_audit.py costs` shows a client's total.

## 4. Weekly tracking

`scripts/weekly_tracking.sh` runs `track` for every client whose question set exists. It is not scheduled until you add it to cron. The change shown compares only the same questions on the same assistants.

## 5. Google profile and reviews

See the `local-presence` skill. Nothing is posted or sent by the scripts.

## 6. Approvals for live posts and WhatsApp sends

Staging is not approval. A person must approve each item in their own terminal, by typing the phrase shown:

```bash
scripts/client.sh smile-dental python scripts/meta_organic_scheduler.py --action approve --post-id POST-123 --content-hash abc123
```

WhatsApp uses `scripts/whatsapp_repurchase.py --action approve --reminder-id <ID> --content-hash <HASH>`. Editing the item cancels the approval, and it expires after 20 minutes. A scheduled Instagram post keeps its approval until its posting time.
