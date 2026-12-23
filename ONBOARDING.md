# Fast Onboarding & 6-Pillar Brand Setup (`ONBOARDING.md`)

Get **Brand Marketing Studio** running on any Windows, macOS, or Linux machine in **under 5 minutes** with **zero host installs** besides Docker.

---

## Step 1 — Build the Isolated Docker Container (Run Once)

```bash
docker build -t brand-studio-devcontainer:latest -f .devcontainer/Dockerfile .
```

Everything (`Pillow`, `imageio-ffmpeg`, `opencv-python-headless`, `kokoro-onnx`, `faster-whisper`, `FFmpeg`, `Chromium`, `Node.js 22`) stays inside the Docker container — zero host pollution.

*(All agents share the single `.agents/skills/` folder with zero duplicate files in Git. Claude Code reads `.agents/skills/` directly via `CLAUDE.md`, or you can optionally run `scripts/sync_agent_skills.ps1` / `./scripts/sync_agent_skills.sh` for local `/skill` autocomplete — `.claude/skills/` is gitignored.)*

---

## Step 2 — Preview the Demo Brand in Local HQ *(Optional — 30 Seconds)*

Want to see the 3-Pod pipeline, `thinking.md` traces, `v1 ↔ v2` visual diff, and `@Agent` iteration UI before adding your own brand? Boot the Docker HQ server right away:

```bash
docker run -d --rm --name brand-studio-hq -p 127.0.0.1:8765:8765 -v "$PWD:/workspace" -w /workspace \
  brand-studio-devcontainer:latest python scripts/hq_server.py --host 0.0.0.0
```

Open **`http://localhost:8765`** in your browser (or open [`ops/hq.html`](ops/hq.html) directly offline).

---

## Step 3 — Configure Optional API Keys Locally (`.env.example` → `.env`)

> **SECURITY RULE:** Never commit `.env` and **never paste API keys into chat**. AI agents in this repo are strictly forbidden from asking for keys or reading `.env`.

```powershell
# Windows PowerShell
Copy-Item .env.example .env
```
```bash
# macOS / Linux
cp .env.example .env
```

Open `.env` in your own editor and fill in only the connectors you use (`META_ACCESS_TOKEN`, `SHOPIFY_STORE_DOMAIN` / `SHOPIFY_ADMIN_TOKEN`, `APIFY_TOKEN`, `WHATSAPP_CLOUD_TOKEN`). Every creative and strategy workflow works offline even with zero API keys configured!

---

## Step 4 — Onboard Your Brand (The 6-Pillar Guided Setup)

Run the interactive bootstrapper inside Docker:

```bash
docker run --rm -it -v "$PWD:/workspace" -w /workspace brand-studio-devcontainer:latest \
  python scripts/onboard_brand.py --interactive
```

Then open the repo in **Google Antigravity / Gemini**, **Claude Code**, or **OpenAI Codex** and say **`"start"`** (or **`"onboard my brand"`**). The **`brand-setup`** wizard walks you through **6 clear pillars** (see [`brand/questionnaire/BRAND_ONBOARDING_INTAKE.md`](brand/questionnaire/BRAND_ONBOARDING_INTAKE.md)):

| Pillar | What You Provide | What the Studio Builds Automatically |
|---|---|---|
| **1. Visual Assets (Images & Videos)** | Logo (`brand/assets/logo/logo_main.png`), product photos/packaging (`brand/inputs/graphic_designer/`), B-roll & reference Reels (`brand/inputs/video_editor/`) | Transparent product cutouts (`make_cutout.py`), `brand/sku_assets.json`, Reel beat sheets (`competitor_spy.py`) |
| **2. Digital Presence** | Website URL, Instagram handle, catalog or price sheet | Mobile storefront CRO snapshot (`storefront_cro_check.py`) & `brand/products.json` (or auto-synced from Shopify) |
| **3. Fonts & Design System** | `.ttf/.otf` fonts + existing Brand Book/Figma/Canva kit — **or none yet!** | If you don't have a design system, the agent **synthesizes a complete `brand/DESIGN.md` + `brand/brand_tokens.json` + 10-Lever Playbook** directly from your logo, packaging, and website |
| **4. Reviews & Ratings** | Customer reviews/ratings/testimonials dropped in `brand/inputs/social_and_copy/customer_reviews/` | Deduplicated `brand/reviews.md` + structured **Win Points** vs. **Pain Points** in `brand/AUDIENCE.md` |
| **5. Marketing & Store Data** | Optional Meta Ads & Shopify APIs in `.env` (or historical CSV exports in `brand/inputs/paid_ads/`) | Read-only baseline audit mapping your **Marketing Strengths & Weaknesses** into `ops/goals.md` |
| **6. Brand Voice, Language & Symbols** | Tone, 3–5 favorite past captions, language/dialect (e.g. English, Hinglish, bilingual), signature symbols/seals/motifs, regional ad compliance | Calibrated `brand/VOICE.md`, `brand/COMPLIANCE.md`, and pinned rules in `brand/memory/human_directives.md` |

---

## Step 5 — Run Either Mode (Your Choice)

- **3-Pod Pipeline:** *"Run `strategy-pod` for Hero Product A"* → hands off brief to `creative-pod` → hands off approved assets to `execution-pod`.
- **Direct Tool Mode:** *"Create 4:5 images for Hero Product A"*, *"Add `glitter-spotlight` and `checklist` video effects to my clip"*, or *"Audit my Shopify store"*.
